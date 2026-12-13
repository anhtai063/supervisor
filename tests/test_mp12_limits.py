"""MP-12-01-A D1-c: durable per-workflow round and repeated-error limits for managed reports.

Real PostgreSQL and real Git. Each test registers its own random project and workflow.
"""
import asyncio
import json
import threading
from uuid import uuid4

import pytest

from modules.bootstrap.infrastructure.postgres_migrations import migrate_postgres
from tests.test_mp12_acceptance import (DSN, agent_call, build_operations, head, make_flow, used)

if DSN:
    import psycopg

pytestmark = pytest.mark.skipif(not DSN, reason="A disposable PostgreSQL database is required")

TASKS_OPEN = "# Tasks\n- [ ] TASK-1\n"


@pytest.fixture
def registry():
    from modules.project.infrastructure.project_registry import ProjectRegistry
    reg = ProjectRegistry(DSN)
    migrate_postgres(DSN)
    return reg


@pytest.fixture
def store():
    from modules.workflow.infrastructure.managed_report_storage import ManagedReportStorage
    return ManagedReportStorage(DSN)


def fail_script(word):
    return f"import sys\nsys.exit({word!r})\n"


def verdict(answer):
    return json.loads(answer)["verdict"]


def rule_of(flow, request_id):
    """The hard rule recorded for the request (verification facts), or None when nothing ran."""
    with psycopg.connect(DSN) as db:
        row = db.execute("SELECT verification->>'hard_rule' FROM managed_report_requests "
                         "WHERE project_id = %s AND request_id = %s", (flow.project, request_id)).fetchone()
    return row[0] if row else None


def stored(flow, request_id):
    with psycopg.connect(DSN) as db:
        return db.execute("SELECT state, response, evidence, verification, round_no FROM managed_report_requests "
                          "WHERE project_id = %s AND request_id = %s", (flow.project, request_id)).fetchone()


def count_verify(monkeypatch):
    from modules.verification.application.verifier import Verifier
    calls = []
    real = Verifier.verify
    monkeypatch.setattr(Verifier, "verify", lambda self, commit: calls.append(commit) or real(self, commit))
    return calls


# ----------------------------------------------------------------------- schema / config

def test_migration_adds_session_counters_with_zero_defaults(registry):
    with psycopg.connect(DSN) as db:
        cols = {r[0]: r for r in db.execute(
            "SELECT column_name, is_nullable, column_default FROM information_schema.columns "
            "WHERE table_name = 'project_workflows'")}
        assert {"session_rounds", "last_signature", "same_error_count"} <= set(cols)
        assert cols["session_rounds"][1] == "NO" and cols["session_rounds"][2] == "0"
        assert cols["same_error_count"][1] == "NO" and cols["same_error_count"][2] == "0"
        assert cols["last_signature"][1] == "YES"
        assert db.execute("SELECT 1 FROM information_schema.columns WHERE table_name = 'managed_report_requests' "
                          "AND column_name = 'round_no'").fetchone()
        assert db.execute("SELECT 1 FROM supervisor_schema_migrations WHERE version = 16").fetchone()


@pytest.mark.parametrize("key,value", [("max_rounds", 0), ("max_rounds", 1001), ("max_rounds", True),
                                       ("max_rounds", "10"), ("max_same_error", 0), ("max_same_error", 101),
                                       ("max_same_error", 2.0), ("max_same_error", False)])
def test_profile_rejects_invalid_limits(tmp_path, registry, key, value):
    flow = make_flow(tmp_path, "badlimit", registry)
    flow.profile[key] = value
    with pytest.raises(ValueError, match="invalid managed round limits"):
        build_operations([flow])


def test_profile_limits_default_to_legacy_values_and_are_configurable(tmp_path, registry):
    plain = make_flow(tmp_path, "plain", registry)
    custom = make_flow(tmp_path, "custom", registry)
    custom.profile.update(max_rounds=4, max_same_error=2)
    router = build_operations([plain, custom])
    executions = router._operations._executions
    one, two = executions[(plain.project, plain.workflow)], executions[(custom.project, custom.workflow)]
    assert (one.max_rounds, one.max_same_error) == (10, 3)
    assert (two.max_rounds, two.max_same_error) == (4, 2)


# ------------------------------------------------------------------------ round limit

async def test_round_limit_blocks_before_verification_and_spend_and_starts_a_new_session(
        tmp_path, registry, store, monkeypatch):
    flow = make_flow(tmp_path, "rounds", registry, budget=5, done=False)
    flow.profile["max_rounds"] = 3
    calls = count_verify(monkeypatch)
    router = build_operations([flow])
    for n in (1, 2, 3):
        assert verdict(await agent_call(router, flow, f"r{n}")) == "continue"
        assert store.session_counters(flow.project, flow.workflow)[0] == n
        if n == 2:  # a restart in the middle of the session keeps the durable counter
            router = build_operations([flow])
    spent, ran = used(flow.project), len(calls)
    assert (spent, ran) == (3, 3)

    answer = json.loads(await agent_call(router, flow, "r4"))
    assert answer["verdict"] == "blocked" and "3" in answer["assessment"]
    assert len(calls) == ran, "the round-limit block must not run any verification"
    assert used(flow.project) == spent, "no LLM spend for a round-limit block"
    state, _, evidence, verification, round_no = stored(flow, "r4")
    assert (state, evidence, verification, round_no) == ("finalized", None, None, 4)
    # blocked closes the session: both counters reset
    assert store.session_counters(flow.project, flow.workflow) == (0, None, 0)
    # the next session starts at round 1
    assert verdict(await agent_call(router, flow, "r5")) == "continue"
    assert stored(flow, "r5")[4] == 1
    assert store.session_counters(flow.project, flow.workflow)[0] == 1


async def test_default_profile_blocks_report_eleven(tmp_path, registry, store, monkeypatch):
    flow = make_flow(tmp_path, "eleven", registry, budget=0, done=False)
    calls = count_verify(monkeypatch)
    router = build_operations([flow])
    for n in range(1, 11):
        assert verdict(await agent_call(router, flow, f"r{n}")) == "continue", n
    assert len(calls) == 10
    answer = json.loads(await agent_call(router, flow, "r11"))
    assert answer["verdict"] == "blocked" and "10" in answer["assessment"]
    assert len(calls) == 10


async def test_done_closes_the_session_and_resets_counters(tmp_path, registry, store):
    flow = make_flow(tmp_path, "done", registry, budget=0)
    router = build_operations([flow])
    assert verdict(await agent_call(router, flow, "r1")) == "done"
    assert store.session_counters(flow.project, flow.workflow) == (0, None, 0)
    assert stored(flow, "r1")[4] == 1


async def test_client_blocker_and_stop_outrank_the_round_limit_and_close_the_session(
        tmp_path, registry, store, monkeypatch):
    flow = make_flow(tmp_path, "precedence", registry, budget=0, done=False)
    flow.profile["max_rounds"] = 1
    calls = count_verify(monkeypatch)
    router = build_operations([flow])
    assert verdict(await agent_call(router, flow, "r1")) == "continue"
    # Round 2 exceeds the limit, but the client's own blocker has precedence (legacy order).
    answer = json.loads(await agent_call(router, flow, "r2", summary="BLOCKED: need a decision"))
    assert answer["verdict"] == "blocked" and "blocker" in answer["assessment"]
    assert len(calls) == 1
    assert store.session_counters(flow.project, flow.workflow) == (0, None, 0)


# --------------------------------------------------------------------- repeated errors

async def test_third_identical_failure_is_blocked_and_the_streak_resets(tmp_path, registry, store):
    flow = make_flow(tmp_path, "same", registry, budget=0, test_script=fail_script("alpha failure"))
    router = build_operations([flow])
    assert verdict(await agent_call(router, flow, "r1")) == "continue"
    assert store.session_counters(flow.project, flow.workflow)[2] == 1
    assert verdict(await agent_call(router, flow, "r2")) == "continue"
    signature = store.session_counters(flow.project, flow.workflow)
    assert signature[0] and signature[1:] == (2,) or signature[2] == 2
    answer = json.loads(await agent_call(router, flow, "r3"))
    assert answer["verdict"] == "blocked" and "3" in answer["assessment"]
    assert rule_of(flow, "r3") == "repeat_error"
    assert store.session_counters(flow.project, flow.workflow) == (0, None, 0)
    # a new session: the same failure starts a fresh streak of one
    assert verdict(await agent_call(router, flow, "r4")) == "continue"
    assert store.session_counters(flow.project, flow.workflow)[2] == 1


async def test_a_different_signature_starts_a_new_streak_and_a_pass_clears_it(tmp_path, registry, store):
    flow = make_flow(tmp_path, "streak", registry, budget=0)
    router = build_operations([flow])
    alpha = flow.commit({"t.py": fail_script("alpha failure"), "TASKS.md": TASKS_OPEN}, "alpha")
    beta = flow.commit({"t.py": fail_script("beta failure"), "TASKS.md": TASKS_OPEN}, "beta")
    fixed = flow.commit({"t.py": "print('ok')\n", "TASKS.md": TASKS_OPEN}, "fixed")

    def report(rid, sha):
        return agent_call(router, flow, rid, commit=sha, task=None, rev=None)

    def counters():
        return store.session_counters(flow.project, flow.workflow)

    assert verdict(await report("a1", alpha)) == "continue" and counters()[2] == 1
    assert verdict(await report("a2", alpha)) == "continue" and counters()[2] == 2
    first_signature = counters()[1]
    assert verdict(await report("b1", beta)) == "continue"
    assert counters()[2] == 1 and counters()[1] != first_signature, "a different signature starts a streak"
    assert verdict(await report("b2", beta)) == "continue" and counters()[2] == 2
    assert verdict(await report("ok", fixed)) == "continue"      # pass, tasks remain
    assert counters()[1:] == (None, 0), "a pass clears the repeated-error counter"
    assert counters()[0] == 5, "a pass keeps the session open"
    # two more failures after the pass are only a streak of two: not blocked
    assert verdict(await report("a3", alpha)) == "continue"
    assert verdict(await report("a4", alpha)) == "continue" and counters()[2] == 2


async def test_max_same_error_is_configurable(tmp_path, registry, store):
    flow = make_flow(tmp_path, "same2", registry, budget=0, test_script=fail_script("gamma failure"))
    flow.profile["max_same_error"] = 2
    router = build_operations([flow])
    assert verdict(await agent_call(router, flow, "r1")) == "continue"
    assert verdict(await agent_call(router, flow, "r2")) == "blocked"
    assert rule_of(flow, "r2") == "repeat_error"


# ------------------------------------------------------ counting rules: replay, claims, STOP

async def test_replay_status_and_duplicates_never_count(tmp_path, registry, store):
    flow = make_flow(tmp_path, "replay2", registry, budget=0, done=False)
    router = build_operations([flow])
    principal = router.authenticate(flow.agent.encode())
    first = await agent_call(router, flow, "r1")
    assert store.session_counters(flow.project, flow.workflow)[0] == 1
    for _ in range(3):
        assert await agent_call(router, flow, "r1") == first
        await router.get_report_status(principal, flow.workflow, "r1")
    router2 = build_operations([flow])  # restart: replay of a finalized request
    assert await agent_call(router2, flow, "r1") == first
    assert store.session_counters(flow.project, flow.workflow)[0] == 1


def test_concurrent_claims_count_exactly_the_claims_that_win(tmp_path, registry, store):
    flow = make_flow(tmp_path, "claims", registry)
    ids = [f"c{i}" for i in range(12)]
    for rid in ids:
        store.register(flow.project, flow.workflow, rid, "a" * 64)
    barrier, claims = threading.Barrier(len(ids)), []

    def worker(rid):
        barrier.wait()
        claims.append(store.claim(flow.project, flow.workflow, rid, uuid4()))

    threads = [threading.Thread(target=worker, args=(rid,)) for rid in ids]
    [t.start() for t in threads]
    [t.join() for t in threads]
    won = [c for c in claims if c is not None]
    assert len(won) == 1 and won[0].round_no == 1
    assert store.session_counters(flow.project, flow.workflow)[0] == 1
    # N sequential claims count exactly N
    assert store.finalize(won[0], {"verdict": "continue", "assessment": "", "next_instruction": ""})
    rest = [rid for rid in ids if rid != won[0].request_id]
    for expected in range(2, 6):
        claim = store.claim(flow.project, flow.workflow, rest[expected], uuid4())
        assert claim.round_no == expected
        assert store.finalize(claim, {"verdict": "continue", "assessment": "", "next_instruction": ""})
    assert store.session_counters(flow.project, flow.workflow)[0] == 5


def test_a_claimed_interrupted_request_counts_once(tmp_path, registry, store):
    flow = make_flow(tmp_path, "interrupted", registry)
    for rid in ("i1", "i2", "i3"):
        store.register(flow.project, flow.workflow, rid, "b" * 64)
    first = store.claim(flow.project, flow.workflow, "i1", uuid4())
    assert store.interrupt(first)
    assert store.session_counters(flow.project, flow.workflow) == (1, None, 0)
    assert store.finalize(first, {"verdict": "blocked"}) is False   # fenced: no counter change
    assert store.session_counters(flow.project, flow.workflow) == (1, None, 0)
    second = store.claim(flow.project, flow.workflow, "i2", uuid4())
    assert second.round_no == 2
    assert store.reconcile_startup() == 1                          # restart interrupts the running one
    assert store.session_counters(flow.project, flow.workflow)[0] == 2
    assert store.claim(flow.project, flow.workflow, "i3", uuid4()).round_no == 3


def test_a_stale_finalize_cannot_touch_the_counters(tmp_path, registry, store):
    flow = make_flow(tmp_path, "stale", registry)
    store.register(flow.project, flow.workflow, "s1", "c" * 64)
    claim = store.claim(flow.project, flow.workflow, "s1", uuid4())
    store.reconcile_startup()
    ok = store.finalize(claim, {"verdict": "blocked", "assessment": "", "next_instruction": ""},
                        signature="x", same_count=2)
    assert ok is False
    assert store.session_counters(flow.project, flow.workflow) == (1, None, 0)


def test_clearing_stop_alone_does_not_reset_counters_but_a_blocked_answer_does(tmp_path, registry, store):
    flow = make_flow(tmp_path, "stopreset", registry)
    for rid in ("p1", "p2"):
        store.register(flow.project, flow.workflow, rid, "d" * 64)
    claim = store.claim(flow.project, flow.workflow, "p1", uuid4())
    assert store.finalize(claim, {"verdict": "continue", "assessment": "", "next_instruction": ""},
                          signature="sig", same_count=2)
    assert store.session_counters(flow.project, flow.workflow) == (1, "sig", 2)
    assert store.set_stop(flow.project, flow.workflow, True)
    assert store.set_stop(flow.project, flow.workflow, False)
    assert store.session_counters(flow.project, flow.workflow) == (1, "sig", 2)
    # a STOP answered to an agent is a blocked verdict, which ends the session (legacy: not "continue")
    assert store.set_stop(flow.project, flow.workflow, True)
    assert store.claim(flow.project, flow.workflow, "p2", uuid4()) is None
    assert store.reject_for_stop(flow.project, flow.workflow, "p2").state == "finalized"
    assert store.session_counters(flow.project, flow.workflow) == (0, None, 0)


async def test_stop_during_a_run_closes_the_session_and_discards_the_streak(
        tmp_path, registry, store, monkeypatch):
    from modules.verification.application.verifier import Verifier
    flow = make_flow(tmp_path, "midstop2", registry, budget=0, test_script=fail_script("delta failure"))
    router = build_operations([flow])
    assert verdict(await agent_call(router, flow, "r1")) == "continue"
    assert store.session_counters(flow.project, flow.workflow)[2] == 1
    real = Verifier.verify

    def verify_then_stop(self, commit):
        result = real(self, commit)
        store.set_stop(flow.project, flow.workflow, True)
        return result

    monkeypatch.setattr(Verifier, "verify", verify_then_stop)
    answer = json.loads(await agent_call(router, flow, "r2"))
    assert answer["verdict"] == "blocked" and "STOP" in answer["assessment"]
    assert store.session_counters(flow.project, flow.workflow) == (0, None, 0)


async def test_counters_are_independent_per_workflow(tmp_path, registry, store):
    a = make_flow(tmp_path, "wa", registry, budget=0, done=False)
    b = make_flow(tmp_path, "wb", registry, budget=0, done=False)
    a.profile["max_rounds"] = 1
    router = build_operations([a, b])
    assert verdict(await agent_call(router, a, "r1")) == "continue"
    assert verdict(await agent_call(router, b, "r1")) == "continue"
    assert verdict(await agent_call(router, b, "r2")) == "continue"
    assert verdict(await agent_call(router, a, "r2")) == "blocked"
    assert store.session_counters(b.project, b.workflow)[0] == 2
    assert store.session_counters(a.project, a.workflow) == (0, None, 0)
