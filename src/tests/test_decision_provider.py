import json
from unittest.mock import AsyncMock, Mock

from config import Config
from engine import Engine
from llm import Reply
from verifier import VerifyResult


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
