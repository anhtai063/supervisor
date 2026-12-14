import pytest

from modules.policy.domain import rules
from modules.verification.application.verifier import VerifyResult


def res(status="pass", phase="test", code=0, timed_out=False, sig="s1", tasks="- [ ] a\n", log="LOG"):
    return VerifyResult(
        status=status, phase=phase, exit_code=code, timed_out=timed_out,
        log_tail=log, signature=None if status == "pass" else sig, tasks_md=tasks,
    )


def decide(result, *, stop=False, round_no=1, max_rounds=10, max_same=3, prev_sig=None, prev_count=0):
    return rules.decide(
        stop=stop, round_no=round_no, max_rounds=max_rounds, max_same_error=max_same,
        result=result, prev_signature=prev_sig, prev_same_count=prev_count,
    )


# ---- TASKS.md
def test_parse_tasks_and_next():
    md = "# T\n- [x] xong\n- [ ] làm cái này\n  - [ ] con\n- [X] cũng xong\nvăn bản\n"
    tasks = rules.parse_tasks(md)
    assert [(t.line_no, t.text, t.done) for t in tasks] == [
        (2, "xong", True), (3, "làm cái này", False), (4, "con", False), (5, "cũng xong", True),
    ]
    assert rules.next_task(md).line_no == 3


@pytest.mark.parametrize("md", ["", None, "# chỉ tiêu đề\n", "- [x] a\n- [X] b\n", "* [ ] sai bullet\n", "-[ ] thiếu cách\n"])
def test_next_task_none(md):
    assert rules.next_task(md) is None


# ---- luật 1: STOP
def test_stop_blocks_without_result():
    d = decide(None, stop=True)
    assert (d.verdict, d.rule) == ("blocked", "stop")


def test_stop_beats_everything():
    d = decide(res(), stop=True, round_no=99, max_rounds=1)
    assert d.rule == "stop"


# ---- luật 2: MAX_ROUNDS
def test_max_rounds_boundary():
    assert decide(res(), round_no=10, max_rounds=10).verdict == "continue"
    d = decide(None, round_no=11, max_rounds=10)
    assert (d.verdict, d.rule) == ("blocked", "max_rounds")


def test_max_rounds_beats_failure_and_pass():
    assert decide(res("fail", "test", 1), round_no=3, max_rounds=2).rule == "max_rounds"
    assert decide(res(tasks=""), round_no=3, max_rounds=2).rule == "max_rounds"


def test_decide_requires_result_when_verifying():
    with pytest.raises(ValueError):
        decide(None)


# ---- luật 3: fail
def test_fail_gives_fix_instruction_with_log():
    d = decide(res("fail", "test", 3, log="AssertionError: boom"))
    assert d.verdict == "continue" and d.rule == "fix_failure"
    assert "AssertionError: boom" not in d.next_instruction
    assert "test" in d.next_instruction and "3" in d.next_instruction
    assert d.same_count == 1 and d.last_signature == "s1"


def test_timeout_and_error_instructions_differ():
    t = decide(res("fail", "test", None, timed_out=True, log="x"))
    assert "quá thời gian" in t.next_instruction
    e = decide(res("error", "git", None, log="không tìm thấy commit"))
    assert "push" in e.next_instruction


def test_same_error_blocks_at_limit():
    d1 = decide(res("fail", sig="A"), max_same=3)
    d2 = decide(res("fail", sig="A"), max_same=3, prev_sig=d1.last_signature, prev_count=d1.same_count)
    assert (d1.verdict, d2.verdict, d2.same_count) == ("continue", "continue", 2)
    d3 = decide(res("fail", sig="A"), max_same=3, prev_sig="A", prev_count=2)
    assert (d3.verdict, d3.rule, d3.same_count) == ("blocked", "repeat_error", 3)
    assert "LOG" not in d3.next_instruction and "phase=test" in d3.next_instruction


def test_different_signature_resets_count():
    d = decide(res("fail", sig="B"), prev_sig="A", prev_count=2)
    assert (d.verdict, d.same_count, d.last_signature) == ("continue", 1, "B")


def test_max_same_error_one_blocks_first_failure():
    assert decide(res("fail"), max_same=1).verdict == "blocked"


def test_pass_resets_counters():
    d = decide(res(), prev_sig="A", prev_count=2)
    assert (d.last_signature, d.same_count) == (None, 0)


# ---- luật 4 và 5
def test_pass_with_task_continues_with_first_unchecked():
    d = decide(res(tasks="- [x] a\n- [ ] b\n- [ ] c\n"))
    assert (d.verdict, d.rule) == ("continue", "next_task")
    assert "dòng 2" in d.next_instruction and ": b" in d.next_instruction


def test_pass_without_tasks_is_done():
    d = decide(res(tasks="- [x] a\n"))
    assert (d.verdict, d.rule) == ("done", "all_done")


@pytest.mark.parametrize("status,phase", [("fail", "build"), ("fail", "test"), ("error", "git"), ("error", "commit")])
@pytest.mark.parametrize("tasks", ["", "- [x] a\n"])
def test_failure_is_never_done(status, phase, tasks):
    """Test fail thì không bao giờ done, kể cả khi hết task."""
    assert decide(res(status, phase, 1, tasks=tasks)).verdict != "done"
