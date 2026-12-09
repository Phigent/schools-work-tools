from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

from .core.errors import ForbiddenError, ValidationError

# Demo identity store. Production deployment should replace this with an IdP
# or a hashed-password store plus server-side sessions.
DEMO_USERS: dict[str, dict[str, str]] = {
    "admin-token": {"name": "教务管理员", "role": "admin"},
    "teacher-token": {"name": "指导教师", "role": "teacher"},
    "viewer-token": {"name": "巡课督导", "role": "viewer"},
}

TOKEN_ENV = {
    "admin-token": "BATCH_ADMIN_TOKEN",
    "teacher-token": "BATCH_TEACHER_TOKEN",
    "viewer-token": "BATCH_VIEWER_TOKEN",
}


def active_users() -> dict[str, dict[str, str]]:
    """Return demo users with optional environment token overrides."""
    return {
        os.environ.get(TOKEN_ENV[token], token): profile
        for token, profile in DEMO_USERS.items()
    }

ROLE_RANK = {"viewer": 0, "teacher": 1, "admin": 2}
WRITE_ROLES = {"teacher", "admin"}


@dataclass(frozen=True)
class User:
    token_name: str
    name: str
    role: str

    @property
    def can_write(self) -> bool:
        return self.role in WRITE_ROLES


def get_user(headers: Any) -> User:
    raw = headers.get("X-API-Key") or headers.get("x-api-key")
    if not raw:
        raise ValidationError("缺少 X-API-Key 请求头", "AUTH_REQUIRED", 401)
    profile = active_users().get(raw.strip())
    if not profile:
        raise ValidationError("无效的访问令牌", "AUTH_INVALID", 401)
    return User(token_name=raw.strip(), name=profile["name"], role=profile["role"])


def require_write(user: User) -> None:
    if not user.can_write:
        raise ForbiddenError("当前角色为只读，不能执行该操作")


def require_role(user: User, role: str) -> None:
    if ROLE_RANK.get(user.role, -1) < ROLE_RANK.get(role, 99):
        raise ForbiddenError(f"需要 {role} 或更高角色权限")


def can_access(user: User, batch: dict) -> bool:
    if user.role == "admin":
        return True
    return batch.get("owner") == user.name


def assert_access(user: User, batch: dict) -> None:
    if not can_access(user, batch):
        raise ForbiddenError("无权访问该批次")


def public_users() -> list[dict[str, str]]:
    """Demo-only token list. Remove this endpoint in production."""
    return [
        {"token": key, "name": p["name"], "role": p["role"]}
        for key, p in active_users().items()
    ]
