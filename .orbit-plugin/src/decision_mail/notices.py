"""Standing fleet notices (design §13): which ids a run names, which notices still stand and
what the plugin remembers about them.

A notice mail owes no answer, so nothing here mints a token or submits anything. Core mails a
notice once and does not fire a member again after a run that failed, so the plugin keeps the
ids it still owes in its state; `notify` and `poll` send them.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

NOTICE_ID = re.compile(r"ntc_[0-9a-f]{16}")
# Members one call accepts; the seeded routine's batch size is the same.
MAX_MEMBERS = 50
# Notices one mail details; the rest are counted (design §13.4).
MAX_SHOWN = 10
# Notices one digest lists at most; the rest are counted.
DIGEST_MAX_NOTICES = 50


def member_ids(value: Any) -> list[str] | None:
    """The notice ids of the state members a run carries, each once; None when malformed."""
    if not isinstance(value, list) or len(value) > MAX_MEMBERS:  # pyright: ignore[reportUnknownArgumentType]
        return None
    found: dict[str, None] = {}
    for member in value:  # pyright: ignore[reportUnknownVariableType]
        key = member.get("key") if isinstance(member, dict) else None  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
        if not isinstance(key, str) or NOTICE_ID.fullmatch(key) is None:
            return None
        found[key] = None
    return list(found)


def dropped_because(notice: Mapping[str, Any]) -> str | None:
    """Why a notice is not mailed any more (design §13.2), or None while it stands.

    Core waits `notice_after` before it names a member, so the age is not judged again.
    """
    status = notice.get("status")
    if status == "expired":
        return "expired"
    if status != "open":
        return "closed"
    author = notice.get("author")
    if notice.get("kind") != "warn" or not isinstance(author, dict):
        return "not_standing"
    return "not_standing" if author.get("class") == "operator" else None  # pyright: ignore[reportUnknownMemberType]


def linked_task(notice: Mapping[str, Any]) -> tuple[str, str]:
    """The linked task's `(id, status)`; empty strings for what the notice does not carry."""
    task = notice.get("linked_task")
    if not isinstance(task, dict):
        return "", ""
    return str(task.get("id") or ""), str(task.get("status") or "")  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
