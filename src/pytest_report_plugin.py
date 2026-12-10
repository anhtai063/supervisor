"""Collect selectors and phases in the pytest process, without test output."""

import json
import os
from pathlib import Path


def pytest_configure(config):
    # With xdist the controller receives reports from every worker.
    if not hasattr(config, "workerinput"):
        config.pluginmanager.register(FailureReport(config))


class FailureReport:
    def __init__(self, config):
        self.config = config
        self.directory = Path.cwd()
        self.destination = Path(os.environ["SUPERVISOR_PYTEST_REPORT"])
        self.failures = []
        self.total = 0

    def _record(self, report, phase):
        if report.failed:
            self.total += 1
            if len(self.failures) < 10 and len(report.nodeid) <= 512:
                self.failures.append([report.nodeid, phase])

    def pytest_runtest_logreport(self, report):
        self._record(report, report.when)

    def pytest_collectreport(self, report):
        self._record(report, "collection")

    def pytest_sessionfinish(self, session):
        def relative(path):
            if path is None:
                return None
            try:
                return path.relative_to(self.directory).as_posix()
            except ValueError:
                return None

        try:
            with self.destination.open("x", encoding="utf-8") as handle:
                json.dump({
                    "root": relative(self.config.rootpath),
                    "config": relative(self.config.inipath),
                    "total": self.total,
                    "failures": self.failures,
                }, handle)
        except OSError:
            # A missing diagnostic report must not override pytest's exit code.
            pass
