"""A runtime advisory consumes quota once, even across a restart and replay."""
import json

import psycopg

from tests.support.workflow import runtime


async def test_isolated_advisory_accounting_canary(runtime, schema_dsn, caplog):
    sentinel = "unique nonpattern private canary string"
    runtime.verifier.verify.return_value.log_tail = sentinel
    for key in ("one", "one", "two"):
        result = await runtime.report(runtime.operations(budget_limit=1), key, sentinel, output=sentinel)
        assert result["verdict"] == "continue"
        assert sentinel not in json.dumps(result)
    with psycopg.connect(schema_dsn) as db:
        assert db.execute("SELECT used FROM project_budget_days").fetchall() == [(1,)]
        rows = db.execute("SELECT verification, review, response FROM managed_report_requests ORDER BY request_id").fetchall()
    assert len(rows) == 2 and rows[0][1] is not None and rows[1][1] is None
    assert sentinel not in json.dumps(rows) and sentinel not in caplog.text
    assert runtime.verifier.verify.call_count == 2
