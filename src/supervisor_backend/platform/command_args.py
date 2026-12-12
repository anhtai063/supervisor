"""Split trusted configuration commands into argv without shell expansion."""
import os
import re
import shlex


_WINDOWS_PARTS = re.compile(r'(\\*)"|(\\+)|([ \t]+)|([^\\\" \t]+)')


def split_command(command: str, *, windows: bool | None = None) -> list[str]:
    if windows is None:
        windows = os.name == "nt"
    if not windows:
        return shlex.split(command)

    # In Windows argv syntax, only backslashes immediately before a quote
    # escape anything. Require balanced quotes in configuration strings.
    args = []
    parts = []
    quoted = False
    offset = 0
    while offset < len(command):
        match = _WINDOWS_PARTS.match(command, offset)
        offset = match.end()
        slashes, literal_slashes, spaces, text = match.groups()
        if slashes is not None:
            parts.append("\\" * (len(slashes) // 2))
            if len(slashes) % 2:
                parts.append('"')
            elif quoted and command.startswith('"', offset):
                parts.append('"')
                offset += 1
            else:
                quoted = not quoted
        elif spaces and not quoted:
            if parts:
                args.append("".join(parts))
                parts.clear()
        else:
            parts.append(literal_slashes or spaces or text)
    if quoted:
        raise ValueError("thiếu dấu nháy kép đóng")
    if parts:
        args.append("".join(parts))
    if args and not args[0]:
        raise ValueError("thiếu tên chương trình")
    if args and args[0].rstrip(" .").lower().endswith((".bat", ".cmd")):
        raise ValueError("cần chương trình thực thi trực tiếp trên Windows")
    return args
