"""Onboarding environment catalog, inventory and artifact validation."""
import json
import os
from pathlib import Path
import subprocess

import pytest

from modules.onboarding.infrastructure import environment_catalog as environment


def test_compatibility_uses_observed_release_lines():
    for output, expected in (
        (b"v22.14.0\n", "22.14.0"), (b"git version 2.49.1.windows.1", "2.49.1"),
        (b"psql (PostgreSQL) 16.4", "16.4"), (b"Python 3.12.0rc1", None),
    ):
        assert environment.observed_version("test", lambda argv: output) == expected
    assert environment.compatible("22.14.5", "22.14.1")
    assert not environment.compatible("22.15.0", "22.14.1")
    assert not environment.compatible("22.14.0", "22.14.1")


def test_inventory_probes_from_the_source_root(monkeypatch):
    source = Path(__file__).resolve().parents[6] / "src"
    calls = []

    def probe(argv, *, cwd, **kwargs):
        calls.append((argv, cwd))
        return subprocess.CompletedProcess(argv, 0, stdout=b"git version 2.49.1")

    monkeypatch.setattr(environment.subprocess, "run", probe)

    environment.inventory(environment.Catalog({}, {}), source=os.environ, probe_root=source,
                          which=lambda name: name if name == "git" else None)

    assert source.is_dir()
    assert calls == [(["git", "--version"], source)]


def test_catalog_rejects_unpinned_artifacts_and_unapproved_profile_input(tmp_path):
    catalog_file = tmp_path / "catalog.json"
    catalog_file.write_text(json.dumps({
        "version": 1, "tools": [{"name": "node", "version": "22.14.1", "artifact": "https://fixture.invalid/node"}],
    }), encoding="utf-8")
    with pytest.raises(ValueError):
        environment.Catalog.load(catalog_file)
    catalog = environment.Catalog({}, {})
    for spec in (
        {"tools": {"node": "22.14.1"}, "services": []},
        {"tools": {}, "services": ["unapproved"]},
        {"tools": {}, "services": [], "command": "arbitrary"},
    ):
        with pytest.raises(environment.EnvironmentError, match="invalid_profile"):
            catalog.validate(spec)


def test_checksum_rejects_binary_before_execution(tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir()
    artifact = tmp_path / "artifact"
    artifact.write_bytes(b"bad artifact")
    release = environment.Release("node", "22.14.5", artifact, "a" * 64)
    installer = environment.EnvironmentInstaller(
        environment.Catalog({("node", release.version): release}, {}), cache, which=lambda name: None,
    )

    def unexpected(argv):
        pytest.fail(f"unexpected executable probe: {argv}")

    with pytest.raises(environment.EnvironmentError, match="artifact_checksum_mismatch"):
        installer.apply({"tools": {"node": release.version}, "services": []}, unexpected, lambda: None, 2)
    assert not list(cache.rglob("node")) or not (cache / "node" / release.version / "node").exists()
    assert not list(cache.rglob(".install-*"))
