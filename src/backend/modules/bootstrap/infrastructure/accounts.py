"""Bind management account operations to storage and password helpers.

Each operation uses the caller's open connection and transaction.
"""
from __future__ import annotations

from uuid import UUID, uuid4

from modules.access.application import account_management
from modules.access.domain.account_rules import AccountError as AccountError
from modules.access.infrastructure import account_queries
from modules.access.infrastructure.accounts import burn_password_check, hash_password, verify_password


def create_account(db, username: str, password: str, role: str, actor: UUID | None = None) -> UUID:
    return account_management.create_account(db, username, password, role, actor, sql=account_queries,
                                             hash_password=hash_password, new_id=uuid4)


def authenticate(db, username, password) -> tuple[UUID, str] | None:
    return account_management.authenticate(db, username, password, sql=account_queries,
                                           burn=burn_password_check, verify_password=verify_password)


def change_password(db, account: UUID, current: str, new: str) -> None:
    account_management.change_password(db, account, current, new, sql=account_queries,
                                       verify_password=verify_password, hash_password=hash_password)


def reset_password(db, actor: UUID, account: UUID, new: str) -> None:
    account_management.reset_password(db, actor, account, new, sql=account_queries, hash_password=hash_password)


def set_role(db, actor: UUID, account: UUID, role: str) -> None:
    account_management.set_role(db, actor, account, role, sql=account_queries)


def set_disabled(db, actor: UUID, account: UUID, disabled: bool) -> None:
    account_management.set_disabled(db, actor, account, disabled, sql=account_queries)


def list_accounts(db) -> list[dict]:
    return account_management.list_accounts(db, sql=account_queries)
