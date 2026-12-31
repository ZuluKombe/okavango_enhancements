"""Verify idempotent, non-activating migration recovery."""
import importlib
import sys
import types
import unittest
from unittest.mock import Mock, patch

try:
    import frappe  # noqa: F401
except ImportError:
    fake = types.ModuleType("frappe")
    fake.whitelist = lambda **kwargs: lambda fn: fn
    utils = types.ModuleType("frappe.utils")
    utils.cint = lambda value: int(value or 0)
    from datetime import date
    utils.getdate = lambda value=None: date.fromisoformat(str(value)) if value else date.today()
    custom = types.ModuleType("frappe.custom.doctype.custom_field.custom_field")
    custom.create_custom_fields = Mock()
    with patch.dict(sys.modules, {
        "frappe": fake,
        "frappe.utils": utils,
        "frappe.custom.doctype.custom_field.custom_field": custom,
    }):
        install = importlib.import_module("okavango_enhancements.cross_company_loan.install")
else:
    install = importlib.import_module("okavango_enhancements.cross_company_loan.install")


class InstallRejected(Exception):
    pass


class InstallTest(unittest.TestCase):
    def setUp(self):
        self.f = Mock()
        self.f.local.site = install.SITE
        self.f.throw.side_effect = InstallRejected
        self.f.get_meta.return_value.issingle = 1
        self.f.get_meta.return_value.has_field.return_value = True
        p = patch.object(install, "frappe", self.f)
        p.start()
        self.addCleanup(p.stop)
        p = patch.object(install, "create_custom_fields")
        self.create = p.start()
        self.addCleanup(p.stop)

    def test_missing_settings_loaded_before_link_fields(self):
        self.f.db.exists.side_effect = [True, False, True]
        install.seed_fields()
        self.f.reload_doc.assert_called_once_with(
            "okavango_enhancements", "doctype", "cross_company_loan_settings", force=True)
        self.f.clear_cache.assert_called_once_with(doctype=install.SETTINGS)
        self.create.assert_called_once_with(install.FIELDS, update=False)

    def test_existing_settings_not_reloaded_or_changed(self):
        self.f.db.exists.side_effect = [True, True, True]
        install.seed_fields()
        self.f.reload_doc.assert_not_called()
        self.f.db.set_value.assert_not_called()
        self.create.assert_called_once_with(install.FIELDS, update=False)

    def test_absent_lending_skips_install(self):
        self.f.db.exists.return_value = False
        install.seed_fields()
        self.f.reload_doc.assert_not_called()
        self.create.assert_not_called()

    def test_failed_reload_stops_install(self):
        self.f.db.exists.side_effect = [True, False, False]
        with self.assertRaises(InstallRejected):
            install.seed_fields()
        self.create.assert_not_called()

    def test_wrong_schema_stops_install(self):
        self.f.db.exists.side_effect = [True, True, True]
        self.f.get_meta.return_value.issingle = 0
        with self.assertRaises(InstallRejected):
            install.seed_fields()
        self.create.assert_not_called()

    def test_missing_field_stops_install(self):
        self.f.db.exists.side_effect = [True, True, True]
        self.f.get_meta.return_value.has_field.side_effect = [True, False]
        with self.assertRaises(InstallRejected):
            install.seed_fields()
        self.create.assert_not_called()

    def test_resolver_wrap_idempotent(self):
        original = ('if doc.against_loan:\n'
                    '    loan.company\n'
                    '    "Mode of Payment Account"\n'
                    '    "custom_salary_advance_loan_product"\n'
                    '    doc.disbursement_account = None\n')
        wrapped = install.wrap_legacy_resolver(original)
        compile(wrapped, "<resolver>", "exec")
        self.assertEqual(install.wrap_legacy_resolver(wrapped), wrapped)

    def test_resolver_preparation_denied_for_non_admin_or_unknown_site(self):
        for user, supported in (("finance@example.invalid", True), ("Administrator", False)):
            self.f.session.user = user
            with patch.object(install, "supported_site", return_value=supported):
                with self.assertRaises(InstallRejected):
                    install.prepare_resolver()
        self.f.get_doc.assert_not_called()

    def test_resolver_preparation_denied_for_active_route(self):
        self.f.session.user = "Administrator"
        with patch.object(install, "supported_site", return_value=True), \
             patch.object(install, "configured_settings", return_value={"enabled": 1}):
            with self.assertRaises(InstallRejected):
                install.prepare_resolver()
        self.f.get_doc.assert_not_called()

    def test_authorized_site_resolver_wrap_changes_only_script(self):
        self.f.session.user = "Administrator"
        doc = self.f.get_doc.return_value
        doc.disabled = 0
        doc.reference_doctype = "Loan Disbursement"
        doc.doctype_event = "Before Validate"
        original = ('if doc.against_loan:\n'
                    '    loan.company\n'
                    '    "Mode of Payment Account"\n'
                    '    "custom_salary_advance_loan_product"\n'
                    '    doc.disbursement_account = None\n')
        doc.script = original
        with patch.object(install, "supported_site", return_value=True), \
             patch.object(install, "configured_settings", return_value=None):
            install.prepare_resolver()
            self.assertEqual(doc.script, install.wrap_legacy_resolver(original))
            install.prepare_resolver()
        doc.save.assert_called_once_with()
        self.f.db.set_value.assert_not_called()

    def test_unknown_resolver_refused(self):
        with self.assertRaises(ValueError):
            install.wrap_legacy_resolver("print('unrecognised')")

    def test_inconsistent_managed_wrapper_refused(self):
        with self.assertRaises(ValueError):
            install.wrap_legacy_resolver(install.MARKER + "\npass")

    def test_production_resolver_requires_saved_disabled_binding(self):
        self.f.local.site = "production.example.invalid"
        self.f.session.user = "Administrator"
        with patch.object(install, "supported_site", return_value=True), \
             patch.object(install, "configured_settings", return_value=None):
            for site, enabled in ((None, 0), (install.SITE, 1), (self.f.local.site, 1)):
                self.f.db.get_single_value.side_effect = lambda dt, field: site if field == "authorized_site" else enabled
                with self.assertRaises(InstallRejected):
                    install.prepare_resolver()
        self.f.get_doc.assert_not_called()
