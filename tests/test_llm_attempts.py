from contextlib import closing

from modules.legacy import storage
from modules.legacy.storage import Storage, connect


def reserve(store, index=1, parent=None, token="round"):
    return store.reserve_llm_attempt(2, token, None, index, parent, "unknown", "1", "1")


def test_restart_refunds_only_proven_unsent_attempts(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "utc_day", lambda: "2026-12-05")
    store = Storage(tmp_path)
    dispatched = reserve(store, token="possibly-sent")
    store.dispatch_llm_attempt(dispatched)
    assert reserve(store, token="unsent")
    assert reserve(store, token="out-of-quota") is None
    monkeypatch.setattr(storage, "utc_day", lambda: "2026-12-06")
    store.reconcile_startup()
    store.reconcile_startup()
    # A late response cannot overwrite an ambiguous outcome.
    store.finish_llm_attempt(dispatched, "success", 10, {"prompt_tokens": 12})
    with closing(connect(store.path, "ro")) as db:
        assert [tuple(row) for row in db.execute("SELECT day, calls FROM llm_budget_days")] == [
            ("2026-12-05", 1),
        ]
        assert [tuple(row) for row in db.execute(
            "SELECT outcome, prompt_tokens FROM llm_attempts ORDER BY round_token",
        )] == [("unknown", None), ("not_sent", None)]


def test_retry_and_usage_are_nullable_per_attempt(tmp_path):
    store = Storage(tmp_path)
    original = reserve(store)
    store.dispatch_llm_attempt(original)
    store.finish_llm_attempt(original, "invalid_schema", 5, {"prompt_tokens": 12})
    retry = reserve(store, 2, original)
    store.dispatch_llm_attempt(retry)
    store.finish_llm_attempt(retry, "success", 8, {"completion_tokens": 3})
    with closing(connect(store.path, "ro")) as db:
        assert [tuple(row) for row in db.execute(
            "SELECT retry_parent, outcome, prompt_tokens, completion_tokens FROM llm_attempts ORDER BY attempt_no",
        )] == [(None, "invalid_schema", 12, None), (original, "success", None, 3)]
