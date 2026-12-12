"""Read allowlisted accounting metrics from a consistent SQLite snapshot."""

import json
from collections import Counter, defaultdict
from contextlib import closing

from modules.legacy.storage import DB_NAME, connect, validate_schema


def metrics(data_dir) -> dict:
    with closing(connect(data_dir / DB_NAME, "ro")) as db:
        db.execute("BEGIN")
        validate_schema(db)
        attempts = list(db.execute(
            "SELECT day, outcome, category, attempt_no, round_write_id, prompt_tokens, completion_tokens "
            "FROM llm_attempts",
        ))
        rounds = [(row[0], json.loads(row[1])) for row in db.execute(
            "SELECT write_id, history_json FROM rounds WHERE origin='live'",
        )]
        budget = dict(db.execute("SELECT day, calls FROM llm_budget_days ORDER BY day"))
    linked = {row["round_write_id"] for row in attempts if row["outcome"] not in {"reserved", "not_sent"}}
    eligible = [(key, row) for key, row in rounds if key in linked or row["rule"] in {"next_task", "fix_failure"}]
    attempted = [(key, row) for key, row in eligible if key in linked]
    fallbacks = sum(row["source"] == "hard_rule_fallback" for _, row in eligible)
    attempted_fallbacks = sum(row["source"] == "hard_rule_fallback" for _, row in attempted)
    retries = [row for row in attempts if row["attempt_no"] == 2 and row["outcome"] not in {"reserved", "not_sent"}]
    days = defaultdict(Counter)
    for row in attempts:
        days[row["day"]][row["outcome"]] += 1
    return {
        "fallback_over_eligible": {"numerator": fallbacks, "denominator": len(eligible)},
        "fallback_over_attempted": {"numerator": attempted_fallbacks, "denominator": len(attempted)},
        "instruction_only_fallbacks": sum(
            row.get("fallback_reason") == "irrelevant_or_empty_instruction" for _, row in attempted
        ),
        "retry_yield": {"numerator": sum(row["outcome"] == "success" for row in retries),
                        "denominator": len(retries)},
        "unknown_charges": sum(row["outcome"] == "unknown" for row in attempts),
        "missing_usage": sum(
            row["outcome"] not in {"reserved", "not_sent"} and
            (row["prompt_tokens"] is None or row["completion_tokens"] is None) for row in attempts
        ),
        "budget_denied": sum(row.get("fallback_reason") == "daily_strong_budget" for _, row in eligible),
        "config_missing": sum(row.get("fallback_reason") == "llm_config" for _, row in eligible),
        "safety_rejections": dict(Counter(
            row["category"] or "unknown" for row in attempts if row["outcome"] == "safety_rejected"
        )),
        "utc_budget": {
            day: {
                "quota_used": used,
                "reserved": days[day]["reserved"],
                "charged": sum(count for state, count in days[day].items() if state not in {"reserved", "not_sent"}),
                "pre_ledger": used - sum(count for state, count in days[day].items() if state != "not_sent"),
            }
            for day, used in budget.items()
        },
    }
