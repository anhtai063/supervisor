"""Opt in with pytest -p tools.testdeps.runtime to observe test imports."""

import builtins
import importlib.util
import sys
from functools import lru_cache, wraps
from pathlib import Path

import pytest

from .report import ROOT, check_import


_observations = pytest.StashKey[set]()


@lru_cache(maxsize=4096)
def _source(filename):
    if not any(group in filename for group in ("tests", "testing", "testkit", "conftest.py")):
        return None
    path = Path(filename).resolve()
    if path.is_relative_to(ROOT):
        relative = path.relative_to(ROOT)
        if relative == Path("conftest.py") or {"tests", "testing", "testkit"}.intersection(relative.parts):
            return relative
    return None


def pytest_configure(config):
    observations = config.stash[_observations] = set()
    original_import = builtins.__import__
    original_module = importlib.import_module

    def observe(name, package, fromlist=()):
        # The caller of the wrapper owns the edge, not the currently running
        # test when production code makes its own transitive imports.
        try:
            caller = sys._getframe(2)
            path = _source(caller.f_code.co_filename)
            if path is None:
                return
            target = importlib.util.resolve_name(name, package)
            # Never consume a caller's iterator a second time.
            if type(fromlist) in (tuple, list) and fromlist:
                for symbol in fromlist:
                    observations.add((path, caller.f_lineno, f"{target}.{symbol}"))
            else:
                observations.add((path, caller.f_lineno, target))
        except Exception:
            # An unresolvable caller or package must not change import behavior.
            return

    @wraps(original_import)
    def traced_import(name, globals=None, locals=None, fromlist=(), level=0):
        result = original_import(name, globals, locals, fromlist, level)
        if level:
            package = globals.get("__package__") if globals else None
            observe("." * level + name, package, fromlist)
        else:
            observe(name, None, fromlist)
        return result

    @wraps(original_module)
    def traced_module(name, package=None):
        result = original_module(name, package)
        observe(name, package)
        return result

    patch = pytest.MonkeyPatch()
    config.add_cleanup(patch.undo)
    patch.setattr(builtins, "__import__", traced_import)
    patch.setattr(importlib, "import_module", traced_module)


def pytest_terminal_summary(terminalreporter, config):
    findings = set()
    unresolved = 0
    for edge in config.stash[_observations].copy():
        try:
            finding = check_import(*edge)
            if finding:
                findings.add(finding)
        except Exception:
            unresolved += 1
    terminalreporter.section(f"Test dependencies (report only): {len(findings)}")
    if unresolved:
        terminalreporter.write_line(f"Could not classify {unresolved} observed imports")
    for owner, path, line, rule, target in sorted(findings):
        terminalreporter.write_line(f"{owner} {path}:{line} {rule} {target}")
