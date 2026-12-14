import os
import sys
import threading
import time

import pytest

from testkit.gitrepo import Sandbox, command, git
from modules.verification.testing.execution import build_process_execution
from modules.policy.testing.verify_result import passing_result
from modules.verification.application.verifier import Verifier, error_signature


@pytest.fixture
def sb(tmp_path):
    return Sandbox(tmp_path)


def make_verifier(sb, **kw):
    cfg = sb.config(**kw)
    return Verifier(cfg.repo_path, cfg.build_cmd, cfg.test_cmd, cfg.test_timeout_sec, work_root=sb.work_root,
                    execution_factory=build_process_execution)


def assert_clean(sb):
    assert os.listdir(sb.work_root) == [], "thư mục tạm còn sót"
    assert len(sb.worktrees()) == 1, "worktree còn đăng ký trong git"


def test_pass(sb):
    sha = sb.commit({})
    r = make_verifier(sb).verify(sha)
    assert r.status == "pass" and r.exit_code == 0
    assert r.resolved_commit == sha
    assert "- [ ] task A" in r.tasks_md
    assert r.log_tail == ""
    assert os.path.exists(sb.marker)
    assert_clean(sb)


def test_short_hash_accepted(sb):
    sha = sb.commit({})
    assert make_verifier(sb).verify(sha[:8]).status == "pass"


def test_managed_verifier_only_executes_commits_on_its_approved_remote_and_branch(sb, tmp_path):
    approved_sha = sb.commit({})
    git(sb.dev, "checkout", "-qb", "unapproved")
    git(sb.dev, "commit", "-q", "--allow-empty", "-m", "unapproved branch")
    git(sb.dev, "push", "-q", "origin", "unapproved")
    git(sb.repo, "fetch", "-q", "origin")
    unapproved_sha = git(sb.repo, "rev-parse", "origin/unapproved")
    cfg = sb.config()
    verifier = Verifier(cfg.repo_path, cfg.build_cmd, cfg.test_cmd, cfg.test_timeout_sec,
                        work_root=sb.work_root, expected_remote=sb.origin, expected_branch="main",
                        execution_factory=build_process_execution)

    assert verifier.verify(unapproved_sha).diagnostic()["code"] == "git_commit_outside_branch"
    assert verifier.verify(approved_sha[:8]).diagnostic()["code"] == "commit_invalid"
    assert not os.path.exists(sb.marker)

    other = Sandbox(tmp_path / "other")
    git(sb.repo, "remote", "set-url", "origin", other.origin)
    assert verifier.verify(approved_sha).diagnostic()["code"] == "git_remote_mismatch"
    assert not os.path.exists(sb.marker)

    git(sb.repo, "remote", "set-url", "origin", sb.origin)
    result = verifier.verify(approved_sha)
    assert result.status == "pass" and result.resolved_commit == approved_sha
    assert os.path.exists(sb.marker)
    assert_clean(sb)


def test_test_fail_reports_exit_code_and_tail(sb):
    sha = sb.commit({"FAIL": "boom here"})
    r = make_verifier(sb).verify(sha)
    assert (r.status, r.phase, r.exit_code, r.timed_out) == ("fail", "test", 3, False)
    assert r.diagnostic_code == "test_failed" and "boom here" not in r.log_tail
    assert r.signature == error_signature("running tests\nTOKEN=<unset>\nboom here\n")
    assert_clean(sb)


def test_build_fail_skips_tests(sb):
    sha = sb.commit({"BUILD_FAIL": "no compile"})
    r = make_verifier(sb).verify(sha)
    assert (r.status, r.phase, r.exit_code) == ("fail", "build", 2)
    assert r.diagnostic_code == "build_failed" and "no compile" not in r.log_tail
    assert not os.path.exists(sb.marker), "test không được chạy khi build fail"
    assert_clean(sb)


def test_empty_build_cmd_skips_build(sb):
    sha = sb.commit({"BUILD_FAIL": "x"})
    r = make_verifier(sb, build_cmd="").verify(sha)
    assert r.status == "pass"


def test_whitespace_test_command_cannot_pass(sb):
    sha = sb.commit({})
    result = make_verifier(sb, test_cmd=" \t ").verify(sha)
    assert (result.status, result.phase, result.diagnostic_code) == (
        "error", "config", "test_command_missing",
    )
    assert not os.path.exists(sb.marker)
    assert_clean(sb)


def test_timeout_kills_and_cleans(sb):
    sha = sb.commit({"SLEEP": "30"})
    t0 = time.monotonic()
    r = make_verifier(sb, test_timeout_sec=1).verify(sha)
    assert time.monotonic() - t0 < 15
    assert (r.status, r.phase, r.timed_out, r.exit_code) == ("fail", "test", True, None)
    assert r.diagnostic_code == "test_timeout"
    assert_clean(sb)


def test_worktree_cleaned_when_run_raises(sb, monkeypatch):
    sha = sb.commit({})
    v = make_verifier(sb)
    real = v._run

    def boom(args, cwd, timeout, env):
        if args[0] == sys.executable:  # chỉ build/test nổ, git vẫn chạy thật
            raise RuntimeError("nổ giữa chừng")
        return real(args, cwd, timeout, env)

    monkeypatch.setattr(v, "_run", boom)
    r = v.verify(sha)
    assert (r.status, r.phase) == ("error", "internal")
    assert r.diagnostic_code == "verifier_internal_error" and "nổ giữa chừng" not in r.log_tail
    assert_clean(sb)


def test_missing_command_is_failure_not_crash(sb):
    sha = sb.commit({})
    r = make_verifier(sb, test_cmd="/khong/ton/tai/cmd").verify(sha)
    assert (r.status, r.phase, r.exit_code) == ("fail", "test", 127)
    assert_clean(sb)


@pytest.mark.parametrize("bad", [
    "", "abc", "abc123", "ABCDEF1", "a" * 41, "-h", "../etc/passwd",
    "abc1234\n", " abc1234", "abc1234 ",
    "abc1234; touch PWNED", "$(touch PWNED)", "`touch PWNED`", "abc1234 && touch PWNED",
    "abc1234|touch PWNED", "abc1234\ntouch PWNED", "HEAD", "main",
])
def test_invalid_commit_rejected_without_running_anything(sb, monkeypatch, bad):
    v = make_verifier(sb)
    calls = []
    monkeypatch.setattr(v, "_run", lambda *a, **k: calls.append(a))
    r = v.verify(bad)
    assert (r.status, r.phase) == ("error", "commit")
    assert calls == [], "không được chạy tiến trình nào với commit không hợp lệ"
    assert not os.path.exists("PWNED") and not os.path.exists(os.path.join(sb.repo, "PWNED"))
    assert_clean(sb)


def test_valid_looking_but_missing_commit_is_error(sb):
    r = make_verifier(sb).verify("deadbeef" * 5)
    assert (r.status, r.phase) == ("error", "git")
    assert_clean(sb)


def test_unpushed_commit_not_found(sb):
    import subprocess
    (open(os.path.join(sb.dev, "x.txt"), "w")).write("x")
    subprocess.run(["git", "add", "-A"], cwd=sb.dev, check=True)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@e", "commit", "-qm", "local"], cwd=sb.dev, check=True)
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=sb.dev, capture_output=True, text=True).stdout.strip()
    r = make_verifier(sb).verify(sha)
    assert r.status == "error" and r.diagnostic_code == "git_resolve_failed"


def test_fetch_failure_is_not_fatal_if_commit_is_local(sb):
    sha = sb.commit({})
    sb_origin_gone = sb.origin + ".moved"
    os.rename(sb.origin, sb_origin_gone)  # fetch sẽ lỗi
    v = make_verifier(sb)
    # commit chưa có ở repo (chưa từng fetch) -> lỗi git, và vẫn dọn sạch
    assert v.verify(sha).status == "error"
    os.rename(sb_origin_gone, sb.origin)
    assert v.verify(sha).status == "pass"  # fetch lại được
    assert_clean(sb)


def test_missing_tasks_md_is_error(sb):
    sha = sb.commit({"TASKS.md": None})
    r = make_verifier(sb).verify(sha)
    assert (r.status, r.phase) == ("error", "tasks")
    assert_clean(sb)


def test_tasks_md_symlink_outside_worktree_ignored(sb, tmp_path):
    secret = tmp_path / "outside.md"
    secret.write_text("- [ ] bí mật\n", encoding="utf-8")
    target = os.path.join(sb.dev, "TASKS.md")
    with open(target, "w", encoding="utf-8") as file:
        file.write(secret.as_posix())
    blob = git(sb.dev, "hash-object", "-w", "--", "TASKS.md")
    # Commit a real Git symlink entry without requiring OS symlink privileges.
    git(sb.dev, "update-index", "--cacheinfo", f"120000,{blob},TASKS.md")
    git(sb.dev, "commit", "-qm", "external task symlink")
    git(sb.dev, "push", "-q", "origin", "HEAD:main")
    sha = git(sb.dev, "rev-parse", "HEAD")
    r = make_verifier(sb).verify(sha)
    assert (r.status, r.phase) == ("error", "tasks")
    assert r.tasks_md is None


def test_argv_roundtrip_and_utf8_tasks(sb):
    args = ["two words", 'with "quotes"', "C:\\dir with spaces\\",
            "", "literal && echo injected; $(echo injected) | %TEMP%"]
    sha = sb.commit({
        "TASKS.md": "# Tasks\n- [ ] kiểm chứng tiếng Việt\n",
        "argv.py": f"import sys\nassert sys.argv[1:] == {args!r}\n",
    })
    result = make_verifier(sb, test_cmd=command(sys.executable, "argv.py", *args)).verify(sha)
    assert result.status == "pass"
    assert result.tasks_md == "# Tasks\n- [ ] kiểm chứng tiếng Việt\n"


def test_service_configuration_not_inherited_by_legacy_commands(sb, monkeypatch):
    for name in ("SUPERVISOR_TOKEN", "SUPERVISOR_ADMIN_SECRET", "SUPERVISOR_VAULT_KEYS",
                 "SUPERVISOR_PORTAL_ACTIVATION", "SUPERVISOR_MCP_HTTPS_ORIGIN", "LLM_KEY"):
        monkeypatch.setenv(name, "fixture-value")
    monkeypatch.setenv("REPOSITORY_BUILD_FLAG", "enabled")
    script = """import os
assert not any(name.startswith("SUPERVISOR_") for name in os.environ)
assert "LLM_KEY" not in os.environ
assert os.environ["REPOSITORY_BUILD_FLAG"] == "enabled"
"""
    sha = sb.commit({"check_env.py": script})
    check = command(sys.executable, "check_env.py")
    result = make_verifier(sb, build_cmd=check, test_cmd=check).verify(sha)
    assert result.status == "pass" and result.log_tail == ""


def test_only_one_verification_at_a_time(sb, monkeypatch):
    v = make_verifier(sb)
    state = {"now": 0, "max": 0}
    guard = threading.Lock()

    def slow(commit):
        with guard:
            state["now"] += 1
            state["max"] = max(state["max"], state["now"])
        time.sleep(0.15)
        with guard:
            state["now"] -= 1
        return passing_result()

    monkeypatch.setattr(v, "_verify_unlocked", slow)
    ts = [threading.Thread(target=v.verify, args=("abc1234",)) for _ in range(5)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert state["max"] == 1


def test_same_failure_gives_same_signature_across_runs(sb):
    a = sb.commit({"FAIL": "same problem"})
    b = sb.commit({"FAIL": "same problem"}, "again")
    v = make_verifier(sb)
    assert v.verify(a).signature == v.verify(b).signature


def test_aborted_verifier_refuses_new_work_without_running_anything(tmp_path):
    marker = tmp_path / "ran"
    verifier = Verifier(str(tmp_path), "", f"python -c \"open(r'{marker}', 'w')\"", 5,
                        execution_factory=build_process_execution)
    verifier.abort()
    result = verifier.verify("a" * 40)
    assert result.status == "error"
    assert not marker.exists()
    verifier.abort()  # idempotent
