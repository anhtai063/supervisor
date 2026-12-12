from modules.legacy import llm
from modules.legacy import storage


def test_legacy_resources_resolve():
    assert (storage._MIGRATION_DIR / "001_r1.sql").is_file()
    assert (storage._MIGRATION_DIR / "010_decision_context.sql").is_file()
    assert llm._PROMPT.name == "supervisor_system.txt"
    assert llm._PROMPT.is_file()
