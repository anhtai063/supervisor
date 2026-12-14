"""Reject tests/ or testing/ in a first-party directory, wheel, ZIP or tarball."""

import argparse
import os
from pathlib import Path
import tarfile
import zipfile


def raise_error(error):
    raise error


def directories(path):
    if path.is_dir():
        for root, names, _ in os.walk(path, onerror=raise_error):
            for name in names:
                yield (Path(root) / name).relative_to(path).as_posix()
    elif zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as archive:
            for entry in archive.infolist():
                yield entry.filename.replace("\\", "/").rpartition("/")[0]
    else:
        with tarfile.open(path) as archive:
            for entry in archive:
                name = entry.name.replace("\\", "/")
                yield name if entry.isdir() else name.rpartition("/")[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifact", type=Path, nargs="+")
    args = parser.parse_args()
    for path in args.artifact:
        try:
            for directory in directories(path):
                if {"tests", "testing"}.intersection(directory.casefold().split("/")):
                    parser.exit(1, f"{path}: test directory found in {directory!r}\n")
        except (OSError, tarfile.TarError, zipfile.BadZipFile) as error:
            parser.error(f"{path}: {error}")


if __name__ == "__main__":
    main()
