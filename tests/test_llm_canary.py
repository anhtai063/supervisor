import json
from dataclasses import replace
from unittest.mock import Mock

import httpx

from modules.legacy import llm
from modules.legacy import storage
from modules.legacy.config import Config
from modules.legacy.engine import Engine
from modules.legacy.llm_metrics import metrics
from modules.ops.interface.storage_admin import export_history
from tests.test_llm import gateway, proposal
from modules.verification.application.verifier import VerifyResult


async def test_isolated_llm_accounting_canary(tmp_path, monkeypatch, caplog):
    data = tmp_path / "data"
    sentinel = "unique nonpattern private canary string"
    cfg = Config(token="fake-token", data_dir=str(data), llm_url="https://gateway.invalid",
                 llm_key="fixture-only-key", daily_strong_budget=5)
    verifier = Mock()
    verifier.verify.return_value = VerifyResult("pass", tasks_md="- [ ] test task")
    engine = Engine(cfg, verifier)
    monkeypatch.setattr(storage, "utc_day", lambda: "2026-12-05")
    abandoned = engine.storage.reserve_llm_attempt(5, "abandoned", None, 1, None, "strong", "2", "2")
    engine.storage.dispatch_llm_attempt(abandoned)
    assert engine.storage.reserve_llm_attempt(5, "unsent", None, 1, None, "strong", "2", "2")

    monkeypatch.setattr(storage, "utc_day", lambda: "2026-12-06")
    engine.storage.reconcile_startup()
    post = Mock(side_effect=[
        gateway(proposal(assessment=sentinel)),
        gateway(proposal(instruction="p\u200bush topic", assessment=sentinel)),
        gateway("{invalid"),
        gateway(proposal(assessment=sentinel)),
        httpx.ReadTimeout(sentinel),
    ])
    monkeypatch.setattr(llm.httpx, "post", post)
    for _ in range(5):
        await engine.report_and_wait(sentinel, "a" * 40)
    assert post.call_count == 5
    assert Engine(replace(cfg, daily_strong_budget=1), verifier).storage.path == engine.storage.path
    observed = metrics(data)
    assert observed["fallback_over_eligible"] == {"numerator": 3, "denominator": 5}
    assert observed["fallback_over_attempted"] == {"numerator": 2, "denominator": 4}
    assert observed["retry_yield"] == {"numerator": 1, "denominator": 1}
    assert observed["unknown_charges"] == 1 and observed["missing_usage"] == 2
    assert observed["budget_denied"] == 1
    assert observed["safety_rejections"] == {"forbidden_command": 1}
    assert observed["utc_budget"] == {
        "2026-12-05": {"quota_used": 1, "reserved": 0, "charged": 1, "pre_ledger": 0},
        "2026-12-06": {"quota_used": 5, "reserved": 0, "charged": 5, "pre_ledger": 0},
    }
    export = tmp_path / "export.jsonl"
    export_history(data, export)
    assert sentinel.encode() not in engine.storage.path.read_bytes()
    assert sentinel not in export.read_text(encoding="utf-8") + caplog.text + json.dumps(observed)
