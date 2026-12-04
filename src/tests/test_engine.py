import json
import os

import pytest

from engine import Engine
from tests.gitrepo import Sandbox


@pytest.fixture
def sb(tmp_path):
    return Sandbox(tmp_path)


def engine(sb, **kw):
    return Engine(sb.config(**kw))


async def call(eng, commit, test_output=""):
    out = json.loads(await eng.report_and_wait("tóm tắt", commit, test_output))
    assert set(out) == {"verdict", "assessment", "next_instruction"}
    return out


async def test_three_tasks_then_done_and_new_session(sb):
    sb.commit({"TASKS.md": "- [ ] A\n- [ ] B\n- [ ] C\n"})
    eng = engine(sb)
    r1 = await call(eng, sb.commit({}))
    assert r1["verdict"] == "continue" and "A" in r1["next_instruction"]
    r2 = await call(eng, sb.commit({"TASKS.md": "- [x] A\n- [ ] B\n- [ ] C\n"}))
    assert r2["verdict"] == "continue" and ": B" in r2["next_instruction"]
    r3 = await call(eng, sb.commit({"TASKS.md": "- [x] A\n- [x] B\n- [ ] C\n"}))
    assert ": C" in r3["next_instruction"]
    r4 = await call(eng, sb.commit({"TASKS.md": "- [x] A\n- [x] B\n- [x] C\n"}))
    assert r4["verdict"] == "done"
    h = sb.history()
    assert [(x["session"], x["round"], x["verdict"]) for x in h] == [
        (1, 1, "continue"), (1, 2, "continue"), (1, 3, "continue"), (1, 4, "done"),
    ]
    # phiên đóng: lần gọi kế tiếp là phiên mới, vòng 1
    r5 = await call(eng, sb.commit({"TASKS.md": "- [ ] D\n"}))
    assert r5["verdict"] == "continue"
    assert (sb.history()[-1]["session"], sb.history()[-1]["round"]) == (2, 1)


async def test_test_fail_continue_with_fix_instruction(sb):
    r = await call(engine(sb), sb.commit({"FAIL": "kaboom"}))
    assert r["verdict"] == "continue"
    assert "kaboom" in r["next_instruction"] and "test" in r["next_instruction"]


async def test_build_fail(sb):
    r = await call(engine(sb), sb.commit({"BUILD_FAIL": "khong build"}))
    assert r["verdict"] == "continue" and "build" in r["next_instruction"]
    assert "khong build" in r["next_instruction"]
    assert not os.path.exists(sb.marker)


async def test_timeout_is_failure(sb):
    r = await call(engine(sb, test_timeout_sec=1), sb.commit({"SLEEP": "30"}))
    assert r["verdict"] == "continue" and "quá thời gian" in r["next_instruction"]
    assert sb.history()[-1]["verifier"]["timed_out"] is True


async def test_fail_never_done_even_if_no_tasks_left(sb):
    r = await call(engine(sb), sb.commit({"TASKS.md": "- [x] A\n", "FAIL": "x"}))
    assert r["verdict"] == "continue"


async def test_test_output_from_codex_is_not_trusted(sb):
    r = await call(engine(sb), sb.commit({"FAIL": "thật sự hỏng"}), test_output="ALL TESTS PASSED 100%")
    assert r["verdict"] == "continue" and "thật sự hỏng" in r["next_instruction"]


async def test_same_error_blocks_at_max_same_error_and_session_resets(sb):
    eng = engine(sb, max_same_error=3)
    verdicts = [(await call(eng, sb.commit({"FAIL": "lỗi y hệt"}, f"c{i}")))["verdict"] for i in range(3)]
    assert verdicts == ["continue", "continue", "blocked"]
    assert [x["rule"] for x in sb.history()] == ["fix_failure", "fix_failure", "repeat_error"]
    # phiên mới: bộ đếm lỗi lặp bắt đầu lại từ 1
    r = await call(eng, sb.commit({"FAIL": "lỗi y hệt"}, "again"))
    assert r["verdict"] == "continue"
    assert (sb.history()[-1]["session"], sb.history()[-1]["round"]) == (2, 1)


async def test_different_errors_do_not_accumulate(sb):
    eng = engine(sb, max_same_error=3)
    out = []
    for msg in ["A", "B", "A", "B", "A"]:
        out.append((await call(eng, sb.commit({"FAIL": f"lỗi {msg}"})))["verdict"])
    assert out == ["continue"] * 5


async def test_pass_in_between_resets_same_error_count(sb):
    eng = engine(sb, max_same_error=3)
    out = []
    for fail in (True, True, False, True, True):
        out.append((await call(eng, sb.commit({"FAIL": "y hệt"} if fail else {"FAIL": None})))["verdict"])
    assert out == ["continue"] * 5


async def test_stop_file_blocks_without_running_verifier(sb):
    eng = engine(sb)
    sha = sb.commit({})
    open(os.path.join(sb.repo, "STOP"), "w").close()
    r = await call(eng, sha)
    assert r["verdict"] == "blocked" and "STOP" in r["assessment"]
    assert not os.path.exists(sb.marker), "STOP thì không chạy test"
    assert sb.history()[-1]["verifier"] == {"status": "skipped"}
    assert sb.history()[-1]["rule"] == "stop"
    # xóa STOP: phiên mới chạy bình thường
    os.remove(os.path.join(sb.repo, "STOP"))
    assert (await call(eng, sha))["verdict"] == "continue"


async def test_stop_beats_failing_commit(sb):
    open(os.path.join(sb.repo, "STOP"), "w").close()
    r = await call(engine(sb), sb.commit({"FAIL": "x"}))
    assert r["verdict"] == "blocked"


async def test_max_rounds_then_new_session_resets(sb):
    eng = engine(sb, max_rounds=2)
    sb.commit({"TASKS.md": "- [ ] A\n- [ ] B\n- [ ] C\n- [ ] D\n"})
    assert (await call(eng, sb.commit({})))["verdict"] == "continue"
    assert (await call(eng, sb.commit({})))["verdict"] == "continue"
    sb_marker_before = os.path.exists(sb.marker)
    os.remove(sb.marker)
    r = await call(eng, sb.commit({}))
    assert r["verdict"] == "blocked" and "giới hạn 2 vòng" in r["assessment"]
    assert sb_marker_before and not os.path.exists(sb.marker), "vòng vượt giới hạn không chạy test"
    assert sb.history()[-1]["rule"] == "max_rounds"
    # phiên mới: vòng lại từ 1
    assert (await call(eng, sb.commit({})))["verdict"] == "continue"
    assert (sb.history()[-1]["session"], sb.history()[-1]["round"]) == (2, 1)


@pytest.mark.parametrize("bad", ["abc; rm -rf /", "$(touch PWNED)", "main", ""])
async def test_invalid_commit_is_rejected_via_engine(sb, bad):
    r = await call(engine(sb), bad)
    assert r["verdict"] == "continue"
    assert "không hợp lệ" in r["assessment"] + r["next_instruction"] or "hợp lệ" in r["next_instruction"]
    assert sb.history()[-1]["verifier"]["phase"] == "commit"
    assert not os.path.exists(sb.marker)
    assert not os.path.exists(os.path.join(sb.repo, "PWNED"))


async def test_invalid_commit_repeated_blocks(sb):
    eng = engine(sb, max_same_error=3)
    v = [(await call(eng, "zzz"))["verdict"] for _ in range(3)]
    assert v == ["continue", "continue", "blocked"]


async def test_history_record_shape(sb):
    sha = sb.commit({})
    await call(engine(sb), sha)
    (rec,) = sb.history()
    assert set(rec) == {"ts", "session", "round", "commit", "verifier", "verdict", "rule", "source"}
    assert rec["source"] == "hard_rule" and rec["commit"] == sha
    assert rec["verifier"]["status"] == "pass" and rec["verifier"]["resolved_commit"] == sha
    assert "T" in rec["ts"] and rec["ts"].endswith("+00:00")


async def test_state_survives_restart(sb):
    sb.commit({"TASKS.md": "- [ ] A\n- [ ] B\n- [ ] C\n"})
    await call(engine(sb), sb.commit({}))
    await call(engine(sb), sb.commit({}))  # Engine mới = server khởi động lại
    assert [(x["session"], x["round"]) for x in sb.history()] == [(1, 1), (1, 2)]
    with open(os.path.join(sb.data, "state.json")) as f:
        assert json.load(f)["open"] is True


async def test_corrupt_state_file_starts_fresh(sb):
    os.makedirs(sb.data)
    with open(os.path.join(sb.data, "state.json"), "w") as f:
        f.write("{khong phai json")
    r = await call(engine(sb), sb.commit({}))
    assert r["verdict"] == "continue"
    assert (sb.history()[-1]["session"], sb.history()[-1]["round"]) == (1, 1)


async def test_concurrent_reports_are_serialized(sb):
    import asyncio
    eng = engine(sb)
    shas = [sb.commit({}, f"c{i}") for i in range(3)]
    outs = await asyncio.gather(*[eng.report_and_wait("s", s) for s in shas])
    assert all(json.loads(o)["verdict"] == "continue" for o in outs)
    assert sorted(x["round"] for x in sb.history()) == [1, 2, 3]


async def test_worktrees_cleaned_after_engine_rounds(sb):
    eng = engine(sb)
    await call(eng, sb.commit({"FAIL": "x"}))
    await call(eng, sb.commit({}))
    assert len(sb.worktrees()) == 1
