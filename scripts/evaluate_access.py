#!/usr/bin/env python3
"""Deterministic read-access decision gate for a generated RLS package.

The gate never reads source content. It resolves the requester, classifies the
requested resource, applies source-permission ceiling and role/grant rules, and
returns JSON. Callers may read ``resource_path`` only after ``decision=ALLOW``.
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

import yaml


DEFAULT_DENIAL = (
    "這份資料需要主管或資料負責人先同意，我現在不能直接提供。"
    "你可以請主管授權，或讓我幫你整理一份不含敏感內容的摘要。"
)


def deny(code: str, *, detail: str | None = None) -> dict[str, Any]:
    result: dict[str, Any] = {
        "decision": "DENY",
        "reason_code": code,
        "message": DEFAULT_DENIAL,
    }
    if detail:
        result["detail"] = detail
    return result


def allow(person: dict[str, Any], source: dict[str, Any], fields: list[str], reason: str) -> dict[str, Any]:
    return {
        "decision": "ALLOW",
        "reason_code": reason,
        "message": "允許讀取最小必要欄位。",
        "person_key": person["person_key"],
        "data_layer": source["data_layer"],
        "department": source.get("department"),
        "source_id": source["source_id"],
        "resource_id": source["resource_id"],
        "fields": fields,
        "resource_path": source["path"],
    }


def parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timestamp must include timezone")
    return parsed.astimezone(timezone.utc)


def safe_relative_path(value: str) -> bool:
    path = PurePosixPath(value)
    return bool(value) and not path.is_absolute() and ".." not in path.parts


def normalize_source(entry: Any, *, layer: str, department: str | None) -> dict[str, Any] | None:
    if not isinstance(entry, dict):
        return None
    source_id = entry.get("source_id")
    resource_id = entry.get("resource_id")
    fields = entry.get("fields")
    path = entry.get("path")
    if not all(isinstance(value, str) and value for value in (source_id, resource_id, path)):
        return None
    if not isinstance(fields, list) or not fields or not all(isinstance(field, str) and field for field in fields):
        return None
    if not safe_relative_path(path):
        return None
    return {
        "source_id": source_id,
        "resource_id": resource_id,
        "fields": fields,
        "path": path,
        "data_layer": layer,
        "department": department,
    }


def classify_resource(matrix: dict[str, Any], source_id: str, resource_id: str) -> tuple[dict[str, Any] | None, str | None]:
    matches: list[dict[str, Any]] = []
    malformed_match = False

    for entry in matrix.get("company_shared_sources", []):
        if isinstance(entry, dict) and entry.get("source_id") == source_id and entry.get("resource_id") == resource_id:
            normalized = normalize_source(entry, layer="company_shared", department=None)
            if normalized:
                matches.append(normalized)
            else:
                malformed_match = True

    for department in matrix.get("departments", []):
        if not isinstance(department, dict):
            continue
        department_key = department.get("department_key")
        if not isinstance(department_key, str) or not department_key:
            continue
        for key, layer in (
            ("general_sources", "department_general"),
            ("sensitive_sources", "department_sensitive"),
        ):
            for entry in department.get(key, []):
                if isinstance(entry, dict) and entry.get("source_id") == source_id and entry.get("resource_id") == resource_id:
                    normalized = normalize_source(entry, layer=layer, department=department_key)
                    if normalized:
                        matches.append(normalized)
                    else:
                        malformed_match = True

    if malformed_match:
        return None, "malformed_resource_classification"
    if not matches:
        return None, "unknown_resource"
    identities = {(item["data_layer"], item.get("department"), item["path"]) for item in matches}
    if len(matches) != 1 or len(identities) != 1:
        return None, "conflicting_resource_classification"
    return matches[0], None


def resolve_person(
    matrix: dict[str, Any],
    discord_user_id: str | None,
    openclaw_sender_id: str | None,
) -> tuple[dict[str, Any] | None, str | None]:
    if not discord_user_id and not openclaw_sender_id:
        return None, "missing_authoritative_identity"
    if discord_user_id and not discord_user_id.isdigit():
        return None, "invalid_discord_user_id"

    people = [person for person in matrix.get("people", []) if isinstance(person, dict)]
    by_discord = [person for person in people if discord_user_id and person.get("discord_user_id") == discord_user_id]
    by_sender = [person for person in people if openclaw_sender_id and person.get("openclaw_sender_id") == openclaw_sender_id]

    if discord_user_id and len(by_discord) != 1:
        return None, "unknown_or_conflicting_identity"
    if openclaw_sender_id and len(by_sender) != 1:
        return None, "unknown_or_conflicting_identity"

    person = by_discord[0] if discord_user_id else by_sender[0]
    if by_discord and by_sender and by_discord[0].get("person_key") != by_sender[0].get("person_key"):
        return None, "conflicting_identity"
    if person.get("status") != "active":
        return None, "inactive_identity"
    if not isinstance(person.get("person_key"), str) or not person.get("person_key"):
        return None, "malformed_identity"
    return person, None


def person_by_key(matrix: dict[str, Any], person_key: str) -> dict[str, Any] | None:
    matches = [
        person
        for person in matrix.get("people", [])
        if isinstance(person, dict) and person.get("person_key") == person_key
    ]
    return matches[0] if len(matches) == 1 else None


def verified_active(person: dict[str, Any] | None) -> bool:
    if not person or person.get("status") != "active":
        return False
    discord_id = person.get("discord_user_id")
    sender_id = person.get("openclaw_sender_id")
    return bool(
        (isinstance(discord_id, str) and discord_id.isdigit())
        or (isinstance(sender_id, str) and sender_id and sender_id != "pending_id")
    )


def grant_allows(
    matrix: dict[str, Any],
    person: dict[str, Any],
    source: dict[str, Any],
    fields: list[str],
    now: datetime,
) -> bool:
    for grant in matrix.get("explicit_grants", []):
        if not isinstance(grant, dict) or grant.get("status") != "active":
            continue
        if grant.get("recipient_person_key") != person.get("person_key"):
            continue
        if grant.get("department") != source.get("department") or grant.get("data_layer") != source.get("data_layer"):
            continue

        recipient = person_by_key(matrix, str(grant.get("recipient_person_key", "")))
        approver = person_by_key(matrix, str(grant.get("approved_by_person_key", "")))
        if not verified_active(recipient) or not verified_active(approver):
            continue
        approver_role = approver.get("role")
        if approver_role != "executive_owner" and not (
            approver_role == "department_lead" and approver.get("department") == source.get("department")
        ):
            continue

        try:
            issued_at = parse_time(str(grant["issued_at"]))
            expires_at = parse_time(str(grant["expires_at"]))
        except (KeyError, TypeError, ValueError):
            continue
        if not issued_at <= now < expires_at:
            continue

        scope = grant.get("resource_scope")
        if not isinstance(scope, dict):
            continue
        source_ids = scope.get("source_ids")
        resource_ids = scope.get("resource_ids")
        allowed_fields = scope.get("fields")
        if not all(isinstance(values, list) and values for values in (source_ids, resource_ids, allowed_fields)):
            continue
        if any("*" in values for values in (source_ids, resource_ids, allowed_fields)):
            continue
        if source["source_id"] not in source_ids or source["resource_id"] not in resource_ids:
            continue
        if not set(fields).issubset(set(allowed_fields)):
            continue
        return True
    return False


def evaluate(
    matrix: dict[str, Any],
    *,
    discord_user_id: str | None,
    openclaw_sender_id: str | None,
    source_id: str,
    resource_id: str,
    fields: list[str],
    source_permission: str,
    now: datetime,
) -> dict[str, Any]:
    person, identity_error = resolve_person(matrix, discord_user_id, openclaw_sender_id)
    if identity_error:
        return deny(identity_error)
    assert person is not None

    source, source_error = classify_resource(matrix, source_id, resource_id)
    if source_error:
        return deny(source_error)
    assert source is not None

    if source_permission != "allow":
        return deny("source_permission_denied")
    if not fields or not set(fields).issubset(set(source["fields"])):
        return deny("fields_out_of_scope")

    role = person.get("role")
    department = person.get("department")
    layer = source["data_layer"]
    owning_department = source.get("department")

    if layer == "company_shared":
        return allow(person, source, fields, "company_shared")
    if role == "executive_owner":
        return allow(person, source, fields, "executive_owner")
    if role == "department_lead" and department == owning_department:
        return allow(person, source, fields, "own_department_lead")
    if role == "department_member" and layer == "department_general" and department == owning_department:
        return allow(person, source, fields, "own_department_general")
    if role == "ai_consultant" and layer == "department_general" and owning_department in person.get("assigned_departments", []):
        return allow(person, source, fields, "assigned_ai_consultant")
    if grant_allows(matrix, person, source, fields, now):
        return allow(person, source, fields, "explicit_grant")
    return deny("role_or_department_denied")


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate one governed read request")
    parser.add_argument("--matrix", required=True)
    parser.add_argument("--discord-user-id")
    parser.add_argument("--openclaw-sender-id")
    parser.add_argument("--source-id", required=True)
    parser.add_argument("--resource-id", required=True)
    parser.add_argument("--fields", required=True, help="Comma-separated exact field names")
    parser.add_argument("--source-permission", choices=("allow", "deny"), required=True)
    parser.add_argument("--now", default=None, help="ISO-8601 time; defaults to current UTC")
    args = parser.parse_args()

    matrix_path = Path(args.matrix).resolve()
    matrix = yaml.safe_load(matrix_path.read_text(encoding="utf-8"))
    if not isinstance(matrix, dict):
        raise SystemExit("matrix must be a mapping")
    fields = [field.strip() for field in args.fields.split(",") if field.strip()]
    now = parse_time(args.now) if args.now else datetime.now(timezone.utc)
    result = evaluate(
        matrix,
        discord_user_id=args.discord_user_id,
        openclaw_sender_id=args.openclaw_sender_id,
        source_id=args.source_id,
        resource_id=args.resource_id,
        fields=fields,
        source_permission=args.source_permission,
        now=now,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
