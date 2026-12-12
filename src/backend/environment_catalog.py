"""Operator-approved executable catalog and project-scoped environment evidence."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import socket
import struct
import subprocess
import tempfile
import time

TOOLS = ("git", "python", "dotnet", "node", "npm", "pnpm", "psql")
KINDS = {"postgresql", "redis"}
MAX_ARTIFACT_BYTES = 256 * 1024 * 1024
VERSION = re.compile(r"(?<![\w.])v?(\d{1,6}\.\d{1,6}(?:\.\d{1,6})?)(?:\.windows\.\d+)?(?![\w.-])")
IDENT = re.compile(r"[a-z][a-z0-9-]{0,31}")


class EnvironmentError(ValueError):
    """A stable diagnostic code safe to display in job history."""


def version_tuple(version):
    match = VERSION.fullmatch(version) if isinstance(version, str) else None
    if not match or match.group(1) != version:
        raise ValueError("invalid tool version")
    return tuple(int(part) for part in (version.split(".") + ["0"])[:3])


def compatible(observed, requested):
    installed, required = version_tuple(observed), version_tuple(requested)
    return installed[:2] == required[:2] and installed >= required


@dataclass(frozen=True)
class Release:
    tool: str
    version: str
    artifact: Path | None
    digest: str | None


@dataclass(frozen=True)
class Service:
    id: str
    kind: str
    host: str
    port: int


@dataclass(frozen=True)
class Catalog:
    releases: dict[tuple[str, str], Release]
    services: dict[str, Service]

    @classmethod
    def load(cls, filename):
        if not filename:
            return cls({}, {})
        data = json.loads(Path(filename).read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("version") != 1 or set(data) - {"version", "tools", "services"}:
            raise ValueError("invalid environment catalog")
        releases = {}
        for item in data.get("tools", []):
            name, version = item["name"], item["version"]
            version_tuple(version)
            if name not in TOOLS or (name, version) in releases or set(item) - {"name", "version", "artifact", "sha256"}:
                raise ValueError("invalid catalog release")
            artifact, digest = item.get("artifact"), item.get("sha256")
            if artifact is not None or digest is not None:
                if (not isinstance(artifact, str) or not Path(artifact).is_absolute()
                        or not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest)):
                    raise ValueError("catalog artifact requires an absolute path and SHA-256")
            releases[name, version] = Release(name, version, Path(artifact) if artifact else None, digest)
        services = {}
        for item in data.get("services", []):
            ident, kind, host, port = (item[key] for key in ("id", "kind", "host", "port"))
            if (not IDENT.fullmatch(ident) or ident in services or kind not in KINDS
                    or not re.fullmatch(r"[A-Za-z0-9.:-]{1,253}", host)
                    or type(port) is not int or not 1 <= port <= 65535):
                raise ValueError("invalid catalog service")
            services[ident] = Service(ident, kind, host, port)
        return cls(releases, services)

    def describe(self):
        return {
            "releases": [{"name": release.tool, "version": release.version, "installable": release.artifact is not None}
                         for release in self.releases.values()],
            "services": [{"id": service.id, "kind": service.kind} for service in self.services.values()],
        }

    def validate(self, profile):
        if not isinstance(profile, dict) or set(profile) != {"tools", "services"}:
            raise EnvironmentError("invalid_profile")
        tools, services = profile["tools"], profile["services"]
        if (not isinstance(tools, dict) or not isinstance(services, list)
                or not all(isinstance(version, str) and (name, version) in self.releases for name, version in tools.items())
                or not all(isinstance(ident, str) and ident in self.services for ident in services)
                or len(set(services)) != len(services)):
            raise EnvironmentError("invalid_profile")
        return {"tools": tools, "services": sorted(services)}


def probe_env():
    names = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP"}
    env = {name: value for name, value in os.environ.items() if name.upper() in names}
    env.update(LC_ALL="C", DOTNET_CLI_TELEMETRY_OPTOUT="1")
    return env


def observed_version(path, command):
    if not path:
        return None
    try:
        output = command([str(path), "--version"])
    except (OSError, subprocess.SubprocessError):
        return None
    match = VERSION.search(output.decode("utf-8", errors="replace"))
    return match.group(1) if match else None


def inventory(catalog):
    def probe(argv):
        return subprocess.run(argv, env=probe_env(), cwd=Path(__file__).resolve().parents[1],
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              timeout=2, check=True).stdout

    tools = []
    for name in TOOLS:
        path = shutil.which(name)
        version = observed_version(path, probe)
        tools.append({
            "name": name, "available": path is not None, "version": version,
            "compatible": [requested for tool, requested in catalog.releases
                           if tool == name and version and compatible(version, requested)],
        })
    return tools


def _copy_digest(source, target, checkpoint):
    digest = sha256()
    size = 0
    while block := source.read(1024 * 1024):
        checkpoint()
        size += len(block)
        if size > MAX_ARTIFACT_BYTES:
            raise EnvironmentError("artifact_size_limit")
        digest.update(block)
        if target is not None:
            target.write(block)
    return digest.hexdigest()


def _check_service(service):
    with socket.create_connection((service.host, service.port), timeout=2) as connection:
        if service.kind == "postgresql":
            # SSLRequest identifies a PostgreSQL listener without supplying credentials.
            connection.sendall(struct.pack("!II", 8, 80877103))
            return connection.recv(1) in (b"S", b"N")
        connection.sendall(b"*1\r\n$4\r\nPING\r\n")
        with connection.makefile("rb") as response:
            reply = response.readline(128)
        return reply == b"+PONG\r\n" or reply.startswith(b"-NOAUTH ")


class EnvironmentInstaller:
    """Installs only trusted, checksum-pinned standalone binaries into an operator-owned shared cache."""

    def __init__(self, catalog, cache):
        self.catalog = catalog
        self.cache = Path(cache).resolve(strict=True)
        if not self.cache.is_dir():
            raise ValueError("invalid environment cache")

    def _cache_path(self, release, *, create=False):
        tool_dir = self.cache / release.tool
        version_dir = tool_dir / release.version
        for directory in (tool_dir, version_dir):
            if create:
                directory.mkdir(exist_ok=True)
            elif not directory.exists() and not directory.is_symlink():
                return None
            if directory.is_symlink() or not directory.is_dir():
                raise EnvironmentError("invalid_tool_cache")
        suffix = ".exe" if os.name == "nt" else ""
        path = version_dir / (release.tool + suffix)
        if path.is_symlink():
            raise EnvironmentError("invalid_tool_cache")
        return path

    def _tool(self, release, command, checkpoint):
        def result(version, source):
            return {"name": release.tool, "requested": release.version, "version": version, "source": source}

        installed = observed_version(shutil.which(release.tool), command)
        if installed and compatible(installed, release.version):
            return result(installed, "host")
        candidates = sorted(
            (candidate for candidate in self.catalog.releases.values()
             if candidate.tool == release.tool and candidate.digest and compatible(candidate.version, release.version)),
            key=lambda candidate: version_tuple(candidate.version),
        )
        for candidate in candidates:
            path = self._cache_path(candidate)
            if not path or not path.exists():
                continue
            if not path.is_file():
                raise EnvironmentError("invalid_tool_cache")
            with path.open("rb") as source:
                if _copy_digest(source, None, checkpoint) != candidate.digest:
                    raise EnvironmentError("artifact_checksum_mismatch")
            version = observed_version(path, command)
            if not version or version_tuple(version) != version_tuple(candidate.version):
                raise EnvironmentError("tool_version_mismatch")
            return result(version, "cache")

        if release.artifact is None:
            raise EnvironmentError("compatible_tool_unavailable")
        path = self._cache_path(release, create=True)
        if not release.artifact.is_file():
            raise EnvironmentError("artifact_unavailable")
        # Preserve the executable suffix on Windows so the trust probe can launch it.
        fd, staging = tempfile.mkstemp(prefix=".install-", suffix=path.suffix, dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as target, release.artifact.open("rb") as source:
                if _copy_digest(source, target, checkpoint) != release.digest:
                    raise EnvironmentError("artifact_checksum_mismatch")
            os.chmod(staging, 0o700)
            version = observed_version(staging, command)
            if not version or version_tuple(version) != version_tuple(release.version):
                raise EnvironmentError("tool_version_mismatch")
            checkpoint()
            # The setup worker owns the global lease. Link also refuses any existing destination.
            os.link(staging, path)
        finally:
            Path(staging).unlink(missing_ok=True)
        return result(version, "installed")

    def apply(self, profile, command, check_cancelled, seconds):
        profile = self.catalog.validate(profile)
        deadline = time.monotonic() + seconds

        def checkpoint():
            check_cancelled()
            if time.monotonic() >= deadline:
                raise EnvironmentError("timeout")

        tools = []
        services = []
        for name, version in profile["tools"].items():
            checkpoint()
            tools.append(self._tool(self.catalog.releases[name, version], command, checkpoint))
        for ident in profile["services"]:
            checkpoint()
            service = self.catalog.services[ident]
            try:
                if not _check_service(service):
                    raise EnvironmentError("service_unavailable")
            except OSError:
                raise EnvironmentError("service_unavailable") from None
            services.append({"id": ident, "kind": service.kind, "protocol_verified": True})
        checkpoint()
        return {"tools": tools, "services": services}
