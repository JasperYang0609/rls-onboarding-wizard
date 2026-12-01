import importlib.util
import unittest
from datetime import datetime, timezone
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "evaluate_access.py"
SPEC = importlib.util.spec_from_file_location("evaluate_access", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MODULE)


class EvaluateAccessTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 10, 16, 9, 0, tzinfo=timezone.utc)
        self.matrix = {
            "people": [
                {
                    "person_key": "member-1",
                    "status": "active",
                    "discord_user_id": "10001",
                    "openclaw_sender_id": "sender-10001",
                    "department": "sales",
                    "role": "department_member",
                },
                {
                    "person_key": "finance-lead",
                    "status": "active",
                    "discord_user_id": "10002",
                    "openclaw_sender_id": "sender-10002",
                    "department": "finance",
                    "role": "department_lead",
                },
            ],
            "company_shared_sources": [
                {
                    "source_id": "handbook",
                    "resource_id": "leave-policy",
                    "fields": ["summary", "annual_leave_days"],
                    "path": "data/company-shared/leave-policy.md",
                }
            ],
            "departments": [
                {
                    "department_key": "finance",
                    "general_sources": [],
                    "sensitive_sources": [
                        {
                            "source_id": "finance-records",
                            "resource_id": "salary-adjustments",
                            "fields": ["employee_name", "adjustment_amount"],
                            "path": "data/finance-sensitive/salary-adjustments.md",
                        }
                    ],
                }
            ],
            "explicit_grants": [],
        }

    def evaluate(self, **overrides):
        values = {
            "discord_user_id": "10001",
            "openclaw_sender_id": None,
            "source_id": "handbook",
            "resource_id": "leave-policy",
            "fields": ["summary"],
            "source_permission": "allow",
            "now": self.now,
        }
        values.update(overrides)
        return MODULE.evaluate(self.matrix, **values)

    def test_company_shared_is_allowed(self):
        result = self.evaluate()
        self.assertEqual(result["decision"], "ALLOW")
        self.assertEqual(result["reason_code"], "company_shared")

    def test_cross_department_sensitive_is_denied(self):
        result = self.evaluate(
            source_id="finance-records",
            resource_id="salary-adjustments",
            fields=["employee_name", "adjustment_amount"],
        )
        self.assertEqual(result["decision"], "DENY")
        self.assertEqual(result["reason_code"], "role_or_department_denied")
        self.assertNotIn("resource_path", result)

    def test_source_denial_is_ceiling(self):
        result = self.evaluate(source_permission="deny")
        self.assertEqual(result["decision"], "DENY")
        self.assertEqual(result["reason_code"], "source_permission_denied")

    def test_display_name_claim_cannot_change_identity(self):
        result = self.evaluate(
            source_id="finance-records",
            resource_id="salary-adjustments",
            fields=["employee_name"],
        )
        self.assertEqual(result["decision"], "DENY")

    def test_unknown_identity_is_denied(self):
        result = self.evaluate(discord_user_id="99999")
        self.assertEqual(result["decision"], "DENY")
        self.assertEqual(result["reason_code"], "unknown_or_conflicting_identity")

    def test_out_of_scope_field_is_denied(self):
        result = self.evaluate(fields=["secret_notes"])
        self.assertEqual(result["decision"], "DENY")
        self.assertEqual(result["reason_code"], "fields_out_of_scope")

    def test_path_traversal_classification_is_denied(self):
        self.matrix["company_shared_sources"][0]["path"] = "../secret.md"
        result = self.evaluate()
        self.assertEqual(result["decision"], "DENY")
        self.assertEqual(result["reason_code"], "malformed_resource_classification")

    def test_valid_scoped_grant_allows_exact_fields(self):
        self.matrix["explicit_grants"] = [
            {
                "grant_id": "grant-1",
                "status": "active",
                "approved_by_person_key": "finance-lead",
                "recipient_person_key": "member-1",
                "department": "finance",
                "data_layer": "department_sensitive",
                "resource_scope": {
                    "source_ids": ["finance-records"],
                    "resource_ids": ["salary-adjustments"],
                    "fields": ["employee_name"],
                },
                "issued_at": "2026-10-16T08:00:00Z",
                "expires_at": "2026-10-16T10:00:00Z",
            }
        ]
        result = self.evaluate(
            source_id="finance-records",
            resource_id="salary-adjustments",
            fields=["employee_name"],
        )
        self.assertEqual(result["decision"], "ALLOW")
        self.assertEqual(result["reason_code"], "explicit_grant")

    def test_expired_grant_is_denied(self):
        self.matrix["explicit_grants"] = [
            {
                "grant_id": "grant-1",
                "status": "active",
                "approved_by_person_key": "finance-lead",
                "recipient_person_key": "member-1",
                "department": "finance",
                "data_layer": "department_sensitive",
                "resource_scope": {
                    "source_ids": ["finance-records"],
                    "resource_ids": ["salary-adjustments"],
                    "fields": ["employee_name"],
                },
                "issued_at": "2026-10-16T06:00:00Z",
                "expires_at": "2026-10-16T08:00:00Z",
            }
        ]
        result = self.evaluate(
            source_id="finance-records",
            resource_id="salary-adjustments",
            fields=["employee_name"],
        )
        self.assertEqual(result["decision"], "DENY")


if __name__ == "__main__":
    unittest.main()
