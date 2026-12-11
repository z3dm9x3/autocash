"""Repair of one buffer record that PostgreSQL does not accept (TZ-03, D-UPL-2).

The steps go one after another, each on top of the previous one; after each the Uploader tries the insert again.
Nothing is read again from Telegram: the same update and the same code give the same record.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from typing import Any

BIGINT_MIN, BIGINT_MAX = -(2**63), 2**63 - 1
# Unix time of the dates PostgreSQL and the modules can take: 1970 .. 2100.
DATE_MIN, DATE_MAX = 0.0, 4102444800.0
SKELETON_TEXT = "[не принято базой]"

# NUL and the control characters other than tab / line feed / carriage return; also lone surrogates.
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff]")
_TEXTS = ("text", "file_name", "media_ref")
_OPTIONAL_NUMBERS = ("sender_id", "reply_to", "src_priority")
# The key of the message and what the pipeline needs to route it (TZ-03, step 3).
SKELETON_FIELDS = ("scope_id", "chat_id", "msg_id", "version", "msg_date", "account_id", "sender_id", "sender_role",
                   "event", "source", "policy", "origin", "media_type", "reply_to", "trace_id", "received_at",
                   "extracted_at", "dedup_key", "dedup_exact", "can_command", "source_roles", "src_priority",
                   "config_version", "kind")


def strip_controls(value: Any) -> Any:
    """Strings without NUL / control characters, recursively in lists and dicts (keys too)."""
    if isinstance(value, str):
        return _CONTROL.sub("", value)
    if isinstance(value, list):
        return [strip_controls(v) for v in value]
    if isinstance(value, dict):
        return {strip_controls(k): strip_controls(v) for k, v in value.items()}
    return value


def _in_bigint(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and BIGINT_MIN <= value <= BIGINT_MAX


def _good_date(value: Any) -> bool:
    return isinstance(value, int | float) and math.isfinite(value) and DATE_MIN <= value <= DATE_MAX


def step_controls(p: dict[str, Any], _: Any) -> list[str]:
    changed = []
    for key in _TEXTS:
        if isinstance(p.get(key), str):
            clean = strip_controls(p[key])
            if clean != p[key]:
                p[key] = clean
                changed.append(key)
    if p.get("features") is not None:
        clean = strip_controls(p["features"])
        if clean != p["features"]:
            p["features"] = clean
            changed.append("features")
    for key in ("sender_role", "dedup_key", "text_hash", "media_type"):
        if isinstance(p.get(key), str) and _CONTROL.search(p[key]):
            p[key] = strip_controls(p[key])
            changed.append(key)
    return [f"управляющие символы: {', '.join(changed)}"] if changed else []


def step_truncate(p: dict[str, Any], max_text: int) -> list[str]:
    text = p.get("text")
    if isinstance(text, str) and len(text) > max_text:
        p["text"] = text[:max_text]
        return [f"текст обрезан: {len(text)} → {max_text}"]
    return []


def step_numbers(p: dict[str, Any], _: Any) -> list[str]:
    changed = []
    for key in _OPTIONAL_NUMBERS:
        if p.get(key) is not None and not _in_bigint(p[key]):
            p[key] = None if key != "src_priority" else 5
            changed.append(key)
    return [f"числа вне bigint: {', '.join(changed)}"] if changed else []


def step_dates(p: dict[str, Any], _: Any) -> list[str]:
    changed = []
    if not _good_date(p.get("msg_date")):
        p["msg_date"] = p.get("received_at")
        changed.append("msg_date")
    if p.get("edit_date") is not None and not _good_date(p["edit_date"]):
        p["edit_date"] = None
        changed.append("edit_date")
    return [f"даты вне диапазона: {', '.join(changed)}"] if changed else []


def make_step_features(extract_features: Callable[[str], Any]) -> Callable[[dict[str, Any], Any], list[str]]:
    def step_features(p: dict[str, Any], _: Any) -> list[str]:
        if p.get("policy") != "full" or not isinstance(p.get("text"), str):
            return []
        p["features"] = strip_controls(extract_features(p["text"]))
        return ["признаки пересчитаны"]

    return step_features


def skeleton(p: dict[str, Any]) -> dict[str, Any]:
    """Only the key fields: the event reaches the modules, its content does not (TZ-03, step 3)."""
    s = {k: strip_controls(p.get(k)) for k in SKELETON_FIELDS if k in p}
    for key in ("sender_id", "reply_to"):
        if s.get(key) is not None and not _in_bigint(s[key]):
            s[key] = None
    if not isinstance(s.get("src_priority"), int) or not _in_bigint(s.get("src_priority")):
        s["src_priority"] = 5
    if not _good_date(s.get("msg_date")):
        s["msg_date"] = s.get("received_at")
    s.update(text=SKELETON_TEXT, text_hash=None, features=None, media_ref=None, file_name=None, edit_date=None,
             forwarded=False, is_command=False, manifest_version=None, repaired="skeleton")
    return s
