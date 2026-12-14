"""Report test dependencies without collecting or importing the test suite."""

import argparse
import ast
import csv
import sys
import tomllib
from pathlib import Path

from .imports import imports, violation
from .signals import signals


ROOT = Path(__file__).resolve().parents[2]
CONFIG = tomllib.loads((ROOT / "docs/refactor/module-map.toml").read_text(encoding="utf-8"))
OWNERS = {f"src/{name}.py": owner for owner, files in CONFIG["modules"].items() for name in files}


def scope(path):
    parts = path.parts
    if parts[:2] == ("tests", "bootstrap"):
        return "bootstrap", "wiring"
    if parts[0] == "tests":
        return (parts[1] if len(parts) > 2 else "support"), "unclassified"
    if parts[0] == "conftest.py":
        return "support", "unclassified"
    if parts[0] == "testkit" or parts[:3] == ("src", "backend", "testkit"):
        return "testkit", "unclassified"
    if "tests" in parts:
        i = parts.index("tests")
        return parts[i - 1], parts[i + 1] if len(parts) > i + 2 else "unclassified"
    if parts[:3] == ("src", "backend", "modules") and parts[4:5] == ("testing",):
        return parts[3], "testing"
    return OWNERS.get(path.as_posix(), "unmapped"), "production"


def check_import(path, line, target):
    owner, layer = scope(path)
    rule = violation(owner, layer, target, CONFIG)
    if rule:
        return owner, path.as_posix(), line, rule, target
    return None


def scan(path):
    tree = ast.parse((ROOT / path).read_bytes(), filename=str(path))
    owner, layer = scope(path)
    for line, target in imports(tree, path):
        finding = check_import(path, line, target)
        if finding:
            yield finding
    if layer != "production":
        for line, rule, target in signals(tree, owner, layer, CONFIG):
            yield owner, path.as_posix(), line, rule, target


def sources():
    yield Path("conftest.py")
    for root in ("src", "tests", "testkit"):
        for file in (ROOT / root).rglob("*.py"):
            path = file.relative_to(ROOT)
            if not any(p.startswith(".") or p in {"node_modules", "__pycache__"} for p in path.parts):
                yield path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="CSV destination (default stdout)")
    parser.add_argument("--check", action="store_true", help="Exit with status 1 if the report contains findings")
    args = parser.parse_args()
    rows = sorted({row for path in sources() for row in scan(path)})
    header = ("owner", "file", "line", "rule", "target")
    if args.output:
        with args.output.open("w", encoding="utf-8", newline="") as stream:
            csv.writer(stream, lineterminator="\n").writerows([header, *rows])
    else:
        csv.writer(sys.stdout, lineterminator="\n").writerows([header, *rows])
    if args.check:
        return 1 if rows else 0


if __name__ == "__main__":
    raise SystemExit(main())
