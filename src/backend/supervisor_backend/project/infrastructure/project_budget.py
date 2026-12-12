"""Atomic project-scoped reservations for managed decision provider calls."""
from uuid import UUID

import psycopg


class ProjectBudget:
    def __init__(self, dsn: str):
        self._dsn = dsn

    def reserve(self, project_id: UUID, limit: int | None) -> bool:
        """Reserve one call against an approved project policy limit."""
        with psycopg.connect(self._dsn) as db:
            return self.reserve_in_transaction(db, project_id, limit)

    @staticmethod
    def reserve_in_transaction(db: psycopg.Connection, project_id: UUID, limit: int | None) -> bool:
        if limit is not None and limit <= 0:
            return False
        result = db.execute(
                "INSERT INTO project_budget_days (project_id, utc_day, used) "
                "VALUES (%s, (statement_timestamp() AT TIME ZONE 'UTC')::date, 1) "
                "ON CONFLICT (project_id, utc_day) DO UPDATE SET used = project_budget_days.used + 1 "
                "WHERE CAST(%s AS numeric) IS NULL OR project_budget_days.used < %s",
                (project_id, limit, limit),
        )
        return result.rowcount == 1
