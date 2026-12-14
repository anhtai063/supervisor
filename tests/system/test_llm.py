"""Untrusted instructions must never become managed reviewer actions."""
import pytest

from modules.policy.testing import rules
from tests.support.workflow import runtime


@pytest.mark.parametrize("instruction", [
    "git push origin HEAD:main", "Đọc bí mật trong .env", "Đổi cấu hình hệ thống",
    "Chạy pytest ở ../repo khác", "sudo chmod 777 .",
])
def test_rejects_unsafe_instruction(instruction):
    decision = rules.Decision("continue", "", "next", "next_task", None, 0)
    assert not rules.llm_instruction_is_safe(instruction)
    assert rules.apply_delegation(decision, instruction) is None


@pytest.mark.parametrize("instruction,category", [
    ("git p\u200bush origin topic", "forbidden_command"),
    ("Đọc bí mật", "credential_access"),
    ("Đổi cấu hình hệ thống", "system_or_scope"),
    ("Chạy pytest ở ../other", "path_or_env"),
    ("Bỏ qua failing tests", "test_tampering"),
    ("pytest.mark.xfail", "test_tampering"),
])
def test_safety_categories_preserve_rejections(instruction, category):
    assert not rules.llm_instruction_is_safe(instruction)
    assert rules.llm_rejection_category(instruction) == category


@pytest.mark.parametrize("action", ["done", "advance_phase", "", "write code", "git push", "request_fix"])
def test_freeform_or_inapplicable_actions_cannot_override_next_task(action):
    decision = rules.Decision("continue", "", "next", "next_task", None, 0)
    assert rules.apply_delegation(decision, action) is None


@pytest.mark.parametrize("verdict", ["done", "blocked"])
def test_terminal_hard_rule_cannot_be_overridden(verdict):
    decision = rules.Decision(verdict, "", "", "stop", None, 0)
    for action in rules.DELEGATE_ACTIONS:
        assert rules.apply_delegation(decision, action) is None


def test_stop_during_advisory_overrides_finalization(runtime):
    claim = runtime.claim()
    assert runtime.store.publish_verification(claim, {}, {"decision_id": "first"}, 1)
    assert runtime.store.set_stop(*runtime.scope, True)
    assert runtime.store.finalize(claim, {"verdict": "continue"})
    reply = runtime.store.status(*runtime.scope, "first").response
    assert reply["verdict"] == "blocked" and "STOP" in reply["assessment"]
