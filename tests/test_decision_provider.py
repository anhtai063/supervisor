import json
from unittest.mock import AsyncMock, Mock

import pytest

from modules.legacy.config import Config
from modules.legacy.engine import Engine
from modules.legacy.llm import Reply
from modules.legacy.llm_metrics import metrics
from tests.test_r6_acceptance import serve_gateway
from modules.verification.application.verifier import VerifyResult


async def test_advisory_provider_preserves_verifier_and_hard_rules(tmp_path):
    config = Config(token="fixture", repo_path=str(tmp_path), data_dir=str(tmp_path),
                    llm_url="https://fixture.invalid", llm_key="fixture-key")
    verifier = Mock()
    verifier.verify.return_value = VerifyResult("pass", tasks_md="- [ ] fixture")
    provider = Mock()
    provider.propose = AsyncMock(return_value=Reply(
        '{"verdict":"done","assessment":"fixture","next_instruction":""}', None, {},
    ))
    engine = Engine(config, verifier, decision_provider=provider)
    report = json.loads(await engine.report_and_wait("fixture", "a" * 40))
    assert report["verdict"] == "continue"
    assert engine.storage.recent()[-1]["fallback_reason"] == "rejected_verdict"
    provider.propose.assert_awaited_once()

    (tmp_path / "STOP").touch()
    stopped = json.loads(await engine.report_and_wait("fixture", "a" * 40))
    assert stopped["verdict"] == "blocked"
    provider.propose.assert_awaited_once()
    verifier.verify.assert_called_once()


@pytest.mark.parametrize("mode", ["internal_llm", "external_api", "external_mcp"])
def test_decision_mode_configuration(monkeypatch, mode):
    monkeypatch.setenv("SUPERVISOR_TOKEN", "fixture")
    monkeypatch.setenv("SUPERVISOR_DECISION_MODE", mode)
    assert Config.from_env().decision_mode == mode
    monkeypatch.setenv("SUPERVISOR_DECISION_MODE", "automatic")
    with pytest.raises(RuntimeError, match="SUPERVISOR_DECISION_MODE"):
        Config.from_env()


@pytest.mark.parametrize("mode", ["external_api", "external_mcp"])
async def test_configured_mode_cannot_fall_back_to_internal(tmp_path, monkeypatch, mode):
    internal = Mock(side_effect=AssertionError("internal provider was not selected"))
    monkeypatch.setattr("modules.legacy.llm.complete", internal)
    config = Config(token="fixture", data_dir=str(tmp_path), llm_url="https://fixture.invalid",
                    llm_key="fixture-key", decision_mode=mode)
    verifier = Mock()
    verifier.verify.return_value = VerifyResult("pass", tasks_md="- [ ] fixture")
    engine = Engine(config, verifier)
    result = json.loads(await engine.report_and_wait("fixture", "a" * 40))
    assert result["verdict"] == "continue"
    assert engine.storage.recent()[-1]["fallback_reason"] == "provider_unavailable"
    internal.assert_not_called()


async def test_single_selected_provider_timeout_keeps_hard_rule(tmp_path, monkeypatch):
    internal = Mock(side_effect=AssertionError("internal provider was not selected"))
    monkeypatch.setattr("modules.legacy.llm.complete", internal)
    provider = Mock()
    provider.propose = AsyncMock(side_effect=TimeoutError)
    config = Config(token="fixture", data_dir=str(tmp_path), llm_url="https://fixture.invalid",
                    llm_key="fixture-key", decision_mode="external_api",
                    decision_api_url="https://provider.invalid", decision_api_key="external-key",
                    decision_api_model="fixture-model", decision_scope="fixture")
    verifier = Mock()
    verifier.verify.return_value = VerifyResult("pass", tasks_md="- [ ] fixture", resolved_commit="a" * 40)
    engine = Engine(config, verifier, decision_provider=provider)
    assert json.loads(await engine.report_and_wait("private summary", "a" * 40, "private test tail"))[
        "verdict"
    ] == "continue"
    assert engine.storage.recent()[-1]["fallback_reason"] == "timeout"
    internal.assert_not_called()
    provider.propose.assert_awaited_once()
    messages = provider.propose.await_args.args[1]
    assert "private" not in json.dumps(messages)
    assert json.loads(messages[-1]["content"])["commit_sha"] == "a" * 40

    verifier.verify.return_value.resolved_commit = "b" * 40
    await engine.report_and_wait("fixture", "a" * 40)
    provider.propose.assert_awaited_once()
    assert engine.storage.recent()[-1]["fallback_reason"] == "provider_unavailable"


async def test_external_api_loopback_uses_its_own_config_and_ledger(tmp_path, monkeypatch):
    internal = Mock(side_effect=AssertionError("internal provider was not selected"))
    monkeypatch.setattr("modules.legacy.llm.complete", internal)
    with serve_gateway(delegated=True) as (url, posts):
        config = Config(token="fixture", data_dir=str(tmp_path), decision_mode="external_api",
                        decision_api_url=url, decision_api_key="fixture-api-secret", decision_api_model="api-model",
                        decision_scope="approved-fixture")
        verifier = Mock()
        verifier.verify.return_value = VerifyResult("pass", tasks_md="- [ ] fixture", resolved_commit="a" * 40)
        engine = Engine(config, verifier)
        answer = json.loads(await engine.report_and_wait("fixture", "a" * 40))
    assert answer["verdict"] == "continue"
    assert posts == [("/chat/completions", "api-model")] * 2
    assert engine.storage.recent()[-1]["usage"] == {"prompt_tokens": 14, "completion_tokens": 6}
    assert sum(row["charged"] for row in metrics(tmp_path)["utc_budget"].values()) == 2
    assert b"fixture-api-secret" not in engine.storage.path.read_bytes()
    internal.assert_not_called()


@pytest.mark.parametrize("proposal,expected", [
    ({"action": "permission_change"}, "blocked"),
    ({"action": "continue", "permissions": "admin"}, "continue"),
    ({"action": "override_hard_rules"}, "continue"),
    ({"action": "advance_phase"}, "continue"),
])
async def test_advisory_api_escalates_reserved_actions_and_rejects_overreach(tmp_path, proposal, expected):
    import hashlib

    async def response(_, messages):
        digest = hashlib.sha256(messages[1]["content"].encode()).hexdigest()
        return Reply(json.dumps({**proposal, "context_digest": digest}), None, {})

    provider = Mock()
    provider.propose = AsyncMock(side_effect=response)
    config = Config(token="fixture", data_dir=str(tmp_path), decision_mode="external_api",
                    decision_api_url="https://provider.invalid", decision_api_key="external-key",
                    decision_api_model="fixture-model", decision_scope="fixture")
    verifier = Mock()
    verifier.verify.return_value = VerifyResult("pass", tasks_md="- [ ] fixture", resolved_commit="a" * 40)
    engine = Engine(config, verifier, decision_provider=provider)
    result = json.loads(await engine.report_and_wait_v2("once", "fixture", "a" * 40))
    assert result["verdict"] == expected
    if expected == "blocked":
        assert result["rule"] == "human_po_required"
    else:
        assert engine.storage.recent()[-1]["fallback_reason"] == "delegation_rejected"
    provider.propose.assert_awaited_once()
