"""Standalone regression tests for the additive staging activation policy."""
import importlib
import sys
import types
import unittest
from unittest.mock import Mock, patch

try:
    import frappe  # noqa: F401
except ImportError:
    stub = types.ModuleType("frappe")
    stub._ = lambda value: value
    stub.whitelist = lambda **kwargs: lambda fn: fn
    utils = types.ModuleType("frappe.utils")
    utils.cint = lambda value: int(value or 0)
    utils.flt = float
    utils.now_datetime = Mock()
    utils.get_datetime = Mock()
    with patch.dict(sys.modules, {"frappe": stub, "frappe.utils": utils}):
        policy = importlib.import_module("okavango_enhancements.finance_gl_approval.desk_settings")
        gl = importlib.import_module("okavango_enhancements.finance_gl_approval.controls")
else:
    from okavango_enhancements.finance_gl_approval import desk_settings as policy, controls as gl


class Rejected(Exception):
    pass


class DeskSettingsTest(unittest.TestCase):
    def setUp(self):
        self.f = Mock()
        self.f.conf = {}
        self.f.local.site = policy.SITE
        self.f.session.user = "Administrator"
        self.f.PermissionError = Rejected
        self.f.throw.side_effect = lambda msg, *args: (_ for _ in ()).throw(Rejected(msg))
        self.f.db.exists.return_value = True
        self.f.db.get_single_value.return_value = 0
        self.f.db.get_value.return_value = 1
        self.f.get_roles.return_value = [policy.ROLE]
        self.f.get_all.side_effect = lambda dt, filters, pluck: [policy.WORKFLOWS[filters["document_type"]]]
        self.f.get_doc.return_value = types.SimpleNamespace(
            workflow_state_field="workflow_state",
            transitions=[types.SimpleNamespace(state="Pending Executive Approval", action="Approve and Post",
                         next_state="Approved", allowed=policy.ROLE, allow_self_approval=0)])
        self.f.get_meta.return_value.has_field.return_value = True
        self.f.get_meta.return_value.issingle = 1
        for module in (policy, gl):
            p = patch.object(module, "frappe", self.f)
            p.start()
            self.addCleanup(p.stop)

    def test_disabled_default(self):
        self.assertFalse(gl._enabled())

    def test_missing_schema_is_not_active(self):
        self.f.db.exists.return_value = False
        self.assertFalse(gl._enabled())
        self.f.db.get_single_value.assert_not_called()

    def test_staging_enabled_uses_fixed_two_executives(self):
        self.f.db.get_single_value.return_value = 1
        self.assertTrue(gl._enabled())
        gl._require_site()
        self.assertEqual(gl._approver_users(), set(policy.APPROVERS))
        for user in policy.APPROVERS:
            self.assertTrue(gl.is_authorized_approver(user))

    def test_admin_guest_and_unlisted_role_holder_denied(self):
        self.f.db.get_single_value.return_value = 1
        for user in ("Administrator", "Guest", "another@example.invalid"):
            with self.subTest(user=user):
                self.assertFalse(gl.is_authorized_approver(user))

    def test_named_user_without_role_denied(self):
        self.f.db.get_single_value.return_value = 1
        self.f.get_roles.return_value = []
        self.assertFalse(gl.is_authorized_approver(policy.APPROVERS[0]))

    def test_copy_to_production_never_activates(self):
        self.f.local.site = "okavango.frappe.cloud"
        self.f.db.get_single_value.return_value = 1
        self.assertFalse(gl._enabled())
        self.f.db.exists.assert_not_called()

    def test_legacy_precedes_staging_desk_setting(self):
        self.f.conf = {gl.FEATURE_FLAG: 1, gl.SITE_KEY: policy.SITE,
                       gl.USERS_KEY: ["legacy1@example.invalid", "legacy2@example.invalid"]}
        self.f.db.get_single_value.return_value = 1
        self.assertTrue(gl._enabled())
        gl._require_site()
        self.assertEqual(gl._approver_users(), set(self.f.conf[gl.USERS_KEY]))
        self.assertFalse(gl.is_authorized_approver(policy.APPROVERS[0]))
        self.f.db.get_single_value.assert_not_called()

    def test_wrong_legacy_site_not_repaired_by_staging_setting(self):
        self.f.conf = {gl.FEATURE_FLAG: 1, gl.SITE_KEY: "wrong-site"}
        self.f.db.get_single_value.return_value = 1
        with self.assertRaises(Rejected):
            gl._require_site()

    def test_malformed_legacy_allowlist_rejected(self):
        self.f.conf = {gl.FEATURE_FLAG: 1, gl.SITE_KEY: policy.SITE, gl.USERS_KEY: ["only-one"]}
        self.f.db.get_single_value.return_value = 1
        with self.assertRaises(Rejected):
            gl._approver_users()

    def test_administrator_can_activate_with_existing_controls(self):
        policy.validate_settings({"enabled": 1})
        self.f.db.set_value.assert_not_called()

    def test_system_manager_cannot_activate(self):
        self.f.session.user = "manager@example.invalid"
        with self.assertRaises(Rejected):
            policy.validate_settings({"enabled": 1})

    def test_activation_outside_staging_blocked(self):
        self.f.local.site = "other-site"
        with self.assertRaises(Rejected):
            policy.validate_settings({"enabled": 1})

    def test_disable_after_activation_blocked(self):
        self.f.db.get_single_value.return_value = 1
        with self.assertRaises(Rejected):
            policy.validate_settings({"enabled": 0})

    def test_legacy_active_prevents_desk_override(self):
        self.f.conf[gl.FEATURE_FLAG] = 1
        with self.assertRaises(Rejected):
            policy.validate_settings({"enabled": 1})

    def test_disabled_executive_rejected(self):
        self.f.db.get_value.return_value = 0
        with self.assertRaises(Rejected):
            policy.validate_settings({"enabled": 1})

    def test_missing_role_rejected(self):
        self.f.get_roles.return_value = []
        with self.assertRaises(Rejected):
            policy.validate_settings({"enabled": 1})

    def test_missing_workflow_rejected(self):
        self.f.get_all.side_effect = None
        self.f.get_all.return_value = []
        with self.assertRaises(Rejected):
            policy.validate_settings({"enabled": 1})

    def test_self_approval_workflow_rejected(self):
        self.f.get_doc.return_value.transitions[0].allow_self_approval = 1
        with self.assertRaises(Rejected):
            policy.validate_settings({"enabled": 1})

    def test_missing_audit_field_rejected(self):
        self.f.get_meta.return_value.has_field.return_value = False
        with self.assertRaises(Rejected):
            policy.validate_settings({"enabled": 1})

    def test_seed_no_activation_or_permission_changes(self):
        policy.seed()
        self.f.reload_doc.assert_not_called()
        self.f.db.set_value.assert_not_called()

    def test_seed_missing_schema_loads_only_schema(self):
        self.f.db.exists.side_effect = [False, True]
        policy.seed()
        self.f.reload_doc.assert_called_once()
        self.f.db.set_value.assert_not_called()

    def test_seed_nonstaging_does_nothing(self):
        self.f.local.site = "other-site"
        policy.seed()
        self.f.db.exists.assert_not_called()

    def test_self_approval_still_blocked_by_central_guard(self):
        self.f.db.get_single_value.return_value = 1
        self.f.session.user = policy.APPROVERS[0]
        doc = types.SimpleNamespace(owner=self.f.session.user, get=lambda key: None)
        with self.assertRaises(Rejected):
            gl._require_approver(doc)


if __name__ == "__main__":
    unittest.main()
