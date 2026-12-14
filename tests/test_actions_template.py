"""Execute the exact isolated runner script with fake HTTPS endpoints."""
import http.client
import json
import textwrap
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest


TEMPLATE = (Path(__file__).resolve().parents[1] / "deploy/supervisor-merge.yml").read_text("utf-8")
JOB, SCRIPT = TEMPLATE.split("        run: |\n")
SCRIPT = textwrap.dedent(SCRIPT)
AUDIENCE = "https://supervisor.example/api/actions"
HEAD, BASE, MERGED = "a" * 40, "b" * 40, "c" * 40


def test_trusted_job():
    assert "on:\n  workflow_dispatch:\n  schedule:" in JOB
    assert "github.ref_protected && github.ref == format('refs/heads/{0}', github.event.repository.default_branch)" in JOB
    assert "github.run_attempt == '1'" in JOB
    assert "environment: supervisor-merge" in JOB
    assert "permissions: {}" in JOB
    assert "    permissions:\n      contents: write\n      id-token: write\n    steps:" in JOB
    assert "uses:" not in JOB and "pull_request" not in JOB and "inputs:" not in JOB
    assert "shell: python3 -I {0}" in JOB and "${{" not in SCRIPT


@pytest.fixture
def execute(monkeypatch):
    for key, value in dict(
        SUPERVISOR_HOST="supervisor.example", DEFAULT_BRANCH="main", MERGE_TOKEN="github",
        GITHUB_REPOSITORY="acme/test", GITHUB_REPOSITORY_ID="17", GITHUB_SHA=BASE,
        GITHUB_REF="refs/heads/main", ACTIONS_ID_TOKEN_REQUEST_TOKEN="issuer",
        ACTIONS_ID_TOKEN_REQUEST_URL="https://issuer.example/token?run=123",
    ).items():
        monkeypatch.setenv(key, value)
    calls = []

    class Connection:
        def __init__(self, host, timeout):
            self.host = host

        def request(self, method, path, data, headers):
            calls.append((method, self.host, path, headers["Authorization"],
                          json.loads(data) if data else None))

        def getresponse(self):
            self.status, self.payload = replies.pop(0)
            if isinstance(self.payload, Exception):
                raise self.payload
            return self

        def read(self, limit):
            return json.dumps(self.payload).encode()[:limit]

        def close(self):
            pass

    replies = []
    monkeypatch.setattr(http.client, "HTTPSConnection", Connection)

    def run(*responses):
        replies.extend(responses)
        exec(compile(SCRIPT, "supervisor-merge.yml", "exec"), {})
        assert not replies

    return run, calls


GRANT = dict(pull_number=42, repository_id=17, base_sha=BASE, head_sha=HEAD, target_branch="main")
AUTH = (200, {"value": "authorize-token"})
REPORT = (200, {"value": "report-token"})


def test_single_exact_merge_with_separate_credentials(execute):
    run, calls = execute
    run(AUTH, (200, GRANT), (200, {"merged": True, "sha": MERGED}), REPORT, (204, None))
    for index in (0, 3):
        method, host, path, bearer, data = calls[index]
        assert (method, host, bearer, data) == ("GET", "issuer.example", "Bearer issuer", None)
        assert parse_qs(urlsplit(path).query) == {"audience": [AUDIENCE], "run": ["123"]}
    assert calls[1] == ("POST", "supervisor.example", "/api/actions/authorize", "Bearer authorize-token", {})
    assert calls[2] == ("PUT", "api.github.com", "/repos/acme/test/pulls/42/merge", "Bearer github",
                        {"sha": HEAD, "merge_method": "squash"})
    assert calls[4] == ("POST", "supervisor.example", "/api/actions/report", "Bearer report-token",
                        {"merged": True, "merge_sha": MERGED})


def test_idle(execute):
    run, calls = execute
    run(AUTH, (204, None))
    assert len(calls) == 2


@pytest.mark.parametrize("status", [302, 401, 403, 409, 500])
def test_denied_or_redirect(execute, status):
    run, calls = execute
    with pytest.raises(SystemExit):
        run(AUTH, (status, GRANT))
    assert len(calls) == 2


@pytest.mark.parametrize("wrong", [
    {"repository_id": 18}, {"pull_number": True}, {"pull_number": -1},
    {"base_sha": HEAD}, {"head_sha": "invalid"}, {"target_branch": "release"},
])
def test_refuse_wrong_binding(execute, wrong):
    run, calls = execute
    with pytest.raises(SystemExit):
        run(AUTH, (200, GRANT | wrong), REPORT, (204, None))
    assert all(call[0] != "PUT" for call in calls)
    assert calls[-1][-1] == {"merged": False, "merge_sha": None}


@pytest.mark.parametrize("response", [
    (200, TimeoutError()), (200, {"merged": False}), (409, None), (307, None),
])
def test_ambiguous_or_rejected_merge_is_not_replayed(execute, response):
    run, calls = execute
    with pytest.raises(SystemExit):
        run(AUTH, (200, GRANT), response, REPORT, (204, None))
    assert [call[0] for call in calls] == ["GET", "POST", "PUT", "GET", "POST"]
    assert calls[-1][-1] == {"merged": False, "merge_sha": None}


def test_report_timeout_does_not_replay(execute):
    run, calls = execute
    with pytest.raises(SystemExit):
        run(AUTH, (200, GRANT), (200, {"merged": True, "sha": MERGED}), REPORT, (200, TimeoutError()))
    assert [call[0] for call in calls] == ["GET", "POST", "PUT", "GET", "POST"]
