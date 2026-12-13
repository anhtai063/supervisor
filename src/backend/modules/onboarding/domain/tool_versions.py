"""Version rules for approved environment tools."""
import re

TOOLS = ("git", "python", "dotnet", "node", "npm", "pnpm", "psql")
VERSION = re.compile(r"(?<![\w.])v?(\d{1,6}\.\d{1,6}(?:\.\d{1,6})?)(?:\.windows\.\d+)?(?![\w.-])")


def version_tuple(version):
    match = VERSION.fullmatch(version) if isinstance(version, str) else None
    if not match or match.group(1) != version:
        raise ValueError("invalid tool version")
    return tuple(int(part) for part in (version.split(".") + ["0"])[:3])


def compatible(observed, requested):
    installed, required = version_tuple(observed), version_tuple(requested)
    return installed[:2] == required[:2] and installed >= required
