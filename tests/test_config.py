import pytest

from modules.legacy.config import Config


def test_missing_token_raises(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)  # không có .env
    monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)
    with pytest.raises(RuntimeError):
        Config.from_env()


def test_defaults(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SUPERVISOR_TOKEN", "x")
    monkeypatch.delenv("SUPERVISOR_HOST", raising=False)
    monkeypatch.delenv("SUPERVISOR_PORT", raising=False)
    c = Config.from_env()
    assert (c.host, c.port) == ("0.0.0.0", 8765)
    assert c.coverage_mode == "observe"


def test_coverage_mode_is_explicit(monkeypatch):
    monkeypatch.setenv("SUPERVISOR_TOKEN", "x")
    monkeypatch.setenv("SUPERVISOR_COVERAGE_MODE", "enforce")
    assert Config.from_env().coverage_mode == "enforce"
    monkeypatch.setenv("SUPERVISOR_COVERAGE_MODE", "unexpected")
    with pytest.raises(RuntimeError, match="SUPERVISOR_COVERAGE_MODE"):
        Config.from_env()


def test_foreign_dotenv_is_ignored(monkeypatch, tmp_path):
    foreign = tmp_path / "checkout"
    foreign.mkdir()
    (foreign / ".env").write_text("SUPERVISOR_TOKEN=fake\nSUPERVISOR_PORT=9999\n")
    monkeypatch.chdir(foreign)
    with monkeypatch.context() as isolated:
        isolated.chdir(tmp_path)
        with pytest.raises(RuntimeError, match="Thiếu SUPERVISOR_TOKEN"):
            Config.from_env()
        isolated.setenv("SUPERVISOR_TOKEN", "x")
        assert Config.from_env().port == 8765


def test_gdb_defaults_and_env(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SUPERVISOR_TOKEN", "x")
    for k in ("REPO_PATH", "BUILD_CMD", "TEST_CMD", "TEST_TIMEOUT_SEC", "MAX_ROUNDS", "MAX_SAME_ERROR", "DATA_DIR"):
        monkeypatch.delenv(k, raising=False)
    c = Config.from_env()
    assert (c.test_timeout_sec, c.max_rounds, c.max_same_error, c.data_dir) == (300, 10, 3, ".")
    monkeypatch.setenv("MAX_ROUNDS", "7")
    monkeypatch.setenv("TEST_CMD", "pytest -q")
    assert Config.from_env().max_rounds == 7


@pytest.mark.parametrize("name,val", [("MAX_ROUNDS", "abc"), ("MAX_ROUNDS", "0"), ("MAX_SAME_ERROR", "-1"), ("TEST_TIMEOUT_SEC", "x")])
def test_bad_numbers_rejected(monkeypatch, tmp_path, name, val):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SUPERVISOR_TOKEN", "x")
    monkeypatch.setenv(name, val)
    with pytest.raises(RuntimeError, match=name):
        Config.from_env()


def test_validate_for_verifier(tmp_path):
    with pytest.raises(RuntimeError, match="REPO_PATH, TEST_CMD"):
        Config(token="x").validate_for_verifier()
    with pytest.raises(RuntimeError, match="không phải thư mục"):
        Config(token="x", repo_path=str(tmp_path / "nope"), test_cmd="t").validate_for_verifier()
    with pytest.raises(RuntimeError, match="TEST_CMD không hợp lệ"):
        Config(token="x", repo_path=str(tmp_path), test_cmd='a "b').validate_for_verifier()
    Config(token="x", repo_path=str(tmp_path), test_cmd="pytest -q").validate_for_verifier()
