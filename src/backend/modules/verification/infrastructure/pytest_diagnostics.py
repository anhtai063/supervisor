"""Prepare and validate the optional, advisory pytest diagnostics."""

import json
import os
import re
import shlex
import shutil
import stat
from pathlib import Path, PurePosixPath
from uuid import uuid4

_MAX_REPORT_BYTES = 32 * 1024
_MAX_FAILURES = 10
_PHASES = {"collection", "setup", "call", "teardown"}
_COMPONENT = re.compile(r"[\w][\w. -]*")
_ITEM = re.compile(r"(?:[\w.]+::)*[\w.]+(?:\[[\w. ,:()+\-\[\]]+\])?")
_SECRET = re.compile(
    r"(?i)\b(?:bearer\s+|sk[-_]|gh[pousr]_|github_pat_|xox[bpars]-)[\w-]+"
    r"|\b[0-9a-f]{24,}\b|\b(?=[\w-]{32,}\b)(?=[\w-]*\d)[\w-]+\b"
)


def _pytest_module_index(args: list[str]) -> int | None:
    options = iter(enumerate(args[1:], start=1))
    for index, option in options:
        if option == "-m":
            return index if args[index + 1:index + 2] == ["pytest"] else None
        if option in {"-W", "-X", "--check-hash-based-pycs"}:
            next(options, None)
        elif not re.fullmatch(r"-(?:[bBdOqRsSuvxP]+|[WX].+)", option):
            return None
    return None


def prepare(args: list[str], env: dict[str, str], scratch: str) -> Path | None:
    """Load a Supervisor-owned plugin for direct pytest commands."""
    executable = Path(args[0]).stem.lower() if args[0].lower().endswith(".exe") else Path(args[0]).name.lower()
    if executable in {"pytest", "py.test"}:
        insert_at = 1
    elif re.fullmatch(r"python(?:\d+(?:\.\d+)?)?", executable):
        module = _pytest_module_index(args)
        if module is None:
            return None
        insert_at = module + 2
    else:
        return None

    name = f"_supervisor_pytest_{uuid4().hex}"
    try:
        directory = Path(scratch) / name
        directory.mkdir(parents=True, mode=0o700)
        shutil.copyfile(Path(__file__).with_name("pytest_report_plugin.py"), directory / f"{name}.py")
    except OSError:
        return None
    report = directory / "report.json"
    env["SUPERVISOR_PYTEST_REPORT"] = str(report)
    env["PYTHONPATH"] = os.pathsep.join(filter(None, (str(directory), env.get("PYTHONPATH"))))
    args[insert_at:insert_at] = ["-p", name]
    return report


def _read_report(path: Path) -> dict:
    try:
        if path.resolve() != path.absolute() or not stat.S_ISREG(path.lstat().st_mode):
            return {}
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                return {}
            data = handle.read(_MAX_REPORT_BYTES + 1)
        content = json.loads(data) if len(data) <= _MAX_REPORT_BYTES else None
        return content if isinstance(content, dict) else {}
    except (OSError, ValueError, RuntimeError):
        return {}


def _safe_path(value: object) -> bool:
    return isinstance(value, str) and len(value) <= 512 and all(
        _COMPONENT.fullmatch(part) for part in value.split("/")
    )


def _safe_text(value: str, secrets: tuple[str, ...]) -> bool:
    return not _SECRET.search(value) and not any(secret in value for secret in secrets)


def failure_details(report: Path | None, exit_code: int | None, timed_out: bool, tracked_path, *, process_env) -> dict:
    if report is None:
        return {"state": "timeout" if timed_out else "unavailable", "failures": [], "report_available": False}
    data = _read_report(report)
    state = "timeout" if timed_out else {
        1: "tests_failed", 2: "interrupted", 3: "runner_error", 4: "usage_error", 5: "no_tests_collected",
    }.get(exit_code, "runner_error")
    total = data.get("total")
    entries = data.get("failures")
    root = data.get("root")
    ini = data.get("config")
    secrets = tuple(value for name, value in process_env.items()
                    if len(value) >= 4 and re.search(r"KEY|TOKEN|PASSWORD|SECRET|DSN", name, re.I))
    if (type(total) is not int or not 0 <= total <= 2**31 - 1 or not isinstance(entries, list)
            or len(entries) > min(total, _MAX_FAILURES)
            or (root != "." and not (_safe_path(root) and _safe_text(root, secrets) and tracked_path(root, True)))):
        if state == "tests_failed":
            state = "report_unavailable"
        return {"state": state, "failures": [], "report_available": False}
    runner = ["python", "-m", "pytest", "-q", "--rootdir", root]
    if _safe_path(ini) and _safe_text(ini, secrets) and tracked_path(ini, False):
        runner.extend(["-c", ini])
    failures = []
    seen = set()
    for entry in entries:
        if not isinstance(entry, list) or len(entry) != 2:
            continue
        nodeid, phase = entry
        if (not isinstance(phase, str) or phase not in _PHASES or not isinstance(nodeid, str)
                or not 0 < len(nodeid) <= 512 or not _safe_text(nodeid, secrets) or (nodeid, phase) in seen):
            continue
        path, separator, item = nodeid.partition("::")
        if not _safe_path(path) or (separator and not _ITEM.fullmatch(item)):
            continue
        selector_path = (PurePosixPath(root) / path).as_posix()
        if not tracked_path(selector_path, phase == "collection"):
            continue
        argv = [*runner, "--", selector_path + (separator + item if separator else "")]
        failures.append({"nodeid": nodeid, "phase": phase, "rerun_argv": argv, "rerun_command": shlex.join(argv)})
        seen.add((nodeid, phase))
    if state in {"interrupted", "tests_failed"} and any(phase == "collection" for _, phase in seen):
        state = "collection_failed"
    return {"state": state, "report_available": True, "total_failures": total, "failures": failures}
