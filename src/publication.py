"""Filesystem operations used to publish a complete backup snapshot."""
from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path


def sync_directory(path: Path) -> None:
    if os.name == "nt":
        # Windows publication uses write-through moves and file fsync.
        # Python's POSIX directory fsync is unavailable on this platform.
        return
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def rename_snapshot(staged: Path, destination: Path) -> None:
    """Move a directory on one filesystem, rejecting even an empty destination."""
    if os.name == "nt":
        from ctypes import wintypes

        move = ctypes.WinDLL("kernel32", use_last_error=True).MoveFileExW
        move.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
        move.restype = wintypes.BOOL
        movefile_write_through = 0x8
        if not move(str(staged.absolute()), str(destination.absolute()), movefile_write_through):
            raise ctypes.WinError(ctypes.get_last_error())
        return

    if sys.platform != "linux":
        raise OSError("atomic no-overwrite snapshot publication is unsupported on this platform")
    libc = ctypes.CDLL(None, use_errno=True)
    try:
        rename = libc.renameat2
    except AttributeError:
        raise OSError("renameat2 is required for snapshot publication") from None
    rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int
    at_fdcwd, rename_noreplace = -100, 1
    if rename(at_fdcwd, os.fsencode(staged), at_fdcwd, os.fsencode(destination), rename_noreplace):
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))
