"""Unit-level controls tests. Native Frappe transactions require staging tests."""
import importlib
import sys
import types
import unittest
from decimal import Decimal
from unittest.mock import Mock, patch

# Permit these control-unit tests to run without a bench.
try:
    import frappe  # noqa: F401
except ImportError:
    fake = types.ModuleType("frappe")
    fake.whitelist = lambda **kwargs: lambda fn: fn
    utils = types.ModuleType("frappe.utils")
    utils.cint = lambda x: int(x or 0)
    from datetime import date
    utils.getdate = lambda x=None: date.fromisoformat(str(x)) if x else date.today()
    with patch.dict(sys.modules, {"frappe": fake, "frappe.utils": utils}):
        controls = importlib.import_module("okavango_enhancements.cross_company_loan.controls")
else:
    controls = importlib.import_module("okavango_enhancements.cross_company_loan.controls")

from okavango_enhancements.cross_company_loan.accounting import ExpectedMovement


class Doc(dict):
    __getattr__ = dict.get

    def get_doc_before_save(self):
        return self.get("old")

    def is_new(self):
        return bool(self.get("new"))


class Rejected(Exception):
    pass


class ControlsTest(unittest.TestCase):
    def setUp(self):
        self.f = Mock()
        self.f.PermissionError = Rejected
        self.f.throw.side_effect = lambda msg, *a: (_ for _ in ()).throw(Rejected(msg))
        self.f.session.user = "finance@example.invalid"
        self.f.local.site = controls.SITE
        self.f.conf = {}
        self.f.get_roles.return_value = ["Salary Advance Finance"]
        self.f.db.exists.return_value = False
        self.patch = patch.object(controls, "frappe", self.f)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.own = ExpectedMovement(controls.OWNER, "Advance", Decimal(500), Decimal(0))
        self.due = ExpectedMovement(controls.OWNER, "Due To", Decimal(0), Decimal(500))
        self.from_ = ExpectedMovement(controls.FUNDER, "Due From", Decimal(500), Decimal(0))
        self.bank = ExpectedMovement(controls.FUNDER, "Bank", Decimal(0), Decimal(500))
        self.moves = (self.own, self.due, self.from_, self.bank)

    def test_unauthorized_finance(self):
        for user, roles in [("Guest", []), ("Administrator", ["Salary Advance Finance"]),
                            ("employee", ["Employee"]), ("hr", ["HR Manager"])]:
            self.f.session.user = user
            self.f.get_roles.return_value = roles
            with self.subTest(user=user), self.assertRaises(Rejected):
                controls.require_finance()

    def test_authorized_finance(self):
        controls.require_finance()
        self.f.throw.assert_not_called()

    def approved_advance(self):
        loan = Doc(name="LOAN-TEST", company=controls.OWNER, applicant_type="Employee",
                   applicant="EMP-TEST", docstatus=1, status="Sanctioned", repay_from_salary=1,
                   disbursed_amount=0, is_secured_loan=0, is_term_loan=1, rate_of_interest=0,
                   loan_application="APP-TEST", loan_product=None, loan_account="Advance",
                   payment_account="Repayment", loan_amount=500)
        app = Doc(name="APP-TEST", company=controls.OWNER, applicant_type="Employee",
                  applicant="EMP-TEST", docstatus=1, workflow_state="Approved",
                  custom_created_loan=loan.name, custom_payment_status="Ready for Payment",
                  custom_disbursement_reference=None, loan_product=None,
                  custom_loan_product_name="Payroll Advance Catering AIRTEL", loan_amount=500,
                  is_term_loan=1, is_secured_loan=0, rate_of_interest=0)
        product = Doc(name=app.custom_loan_product_name, company=controls.OWNER, disabled=0,
                      loan_account="Advance", payment_account="Repayment", loan_charges=[],
                      rate_of_interest=0)
        records = {("Loan", loan.name): loan, ("Loan Application", app.name): app,
                   ("Loan Product", product.name): product}
        self.f.get_doc.side_effect = lambda doctype, name: records[(doctype, name)]
        self.f.db.get_value.return_value = controls.OWNER
        return loan, app, product

    def test_legacy_approved_product_resolves_without_backfill(self):
        loan, app, product = self.approved_advance()
        self.assertEqual(controls.loan_and_application(loan.name), (loan, app))
        self.assertIs(controls.resolve_approved_product(loan, app), product)
        self.assertIsNone(loan.loan_product)
        self.assertIsNone(app.loan_product)
        self.f.db.set_value.assert_not_called()

    def test_native_product_compatibility(self):
        loan, app, product = self.approved_advance()
        loan["loan_product"] = app["loan_product"] = product.name
        app["custom_loan_product_name"] = None
        self.assertIs(controls.resolve_approved_product(loan, app), product)

    def test_mixed_native_and_custom_product_match(self):
        for field in ("loan", "application"):
            with self.subTest(field=field):
                loan, app, product = self.approved_advance()
                (loan if field == "loan" else app)["loan_product"] = product.name
                self.assertIs(controls.resolve_approved_product(loan, app), product)

    def test_missing_legacy_product_rejected(self):
        loan, app, product = self.approved_advance()
        app["custom_loan_product_name"] = None
        with self.assertRaises(Rejected):
            controls.resolve_approved_product(loan, app)
        loan["loan_product"] = product.name
        with self.assertRaises(Rejected):
            controls.resolve_approved_product(loan, app)

    def test_conflicting_native_or_custom_product_rejected(self):
        for field in ("loan", "application", "custom"):
            with self.subTest(field=field):
                loan, app, product = self.approved_advance()
                if field == "custom":
                    loan["loan_product"] = app["loan_product"] = product.name
                    app["custom_loan_product_name"] = "Other"
                else:
                    (loan if field == "loan" else app)["loan_product"] = "Other"
                with self.assertRaises(Rejected):
                    controls.resolve_approved_product(loan, app)

    def test_wrong_legacy_product_metadata_rejected(self):
        for field, bad in (("name", "Other"), ("company", controls.FUNDER),
                           ("disabled", 1), ("loan_account", "Other"),
                           ("payment_account", "Other"), ("rate_of_interest", 1),
                           ("loan_charges", ["Charge"])):
            with self.subTest(field=field):
                loan, app, product = self.approved_advance()
                product[field] = bad
                with self.assertRaises(Rejected):
                    controls.resolve_approved_product(loan, app)

    def test_mismatched_approved_legacy_terms_rejected(self):
        for field, bad in (("loan_amount", 501), ("is_term_loan", 0),
                           ("is_secured_loan", 1), ("rate_of_interest", 1)):
            with self.subTest(field=field):
                loan, app, product = self.approved_advance()
                app[field] = bad
                with self.assertRaises(Rejected):
                    controls.resolve_approved_product(loan, app)

    def test_legacy_mapping_does_not_bypass_application_approval(self):
        for field, bad in (("docstatus", 0), ("workflow_state", "Draft"),
                           ("custom_payment_status", "Disbursed"), ("applicant", "Other"),
                           ("company", controls.FUNDER), ("custom_created_loan", "Other"),
                           ("custom_disbursement_reference", "LD")):
            with self.subTest(field=field):
                loan, app, product = self.approved_advance()
                app[field] = bad
                with self.assertRaises(Rejected):
                    controls.loan_and_application(loan.name)

    def test_managed_legacy_disbursement_native_product_guard(self):
        loan, app, product = self.approved_advance()
        journal = Doc(name="JE", docstatus=1, workflow_state="Approved", posting_date="2026-12-27",
                      mode_of_payment="Airtel", custom_cross_company_loan=loan.name,
                      custom_cross_company_due_to="Due To")
        ld = Doc(against_loan=loan.name, company=controls.OWNER, applicant=loan.applicant,
                 applicant_type="Employee", loan_product=None, loan_account=loan.loan_account,
                 disbursement_account="Due To", disbursed_amount=loan.loan_amount,
                 custom_mode_of_payment="Airtel", disbursement_date="2026-12-27",
                 custom_cross_company_funding_journal=journal.name)
        get = self.f.get_doc.side_effect
        self.f.get_doc.side_effect = lambda doctype, name: journal if doctype == "Journal Entry" else get(doctype, name)
        scope = controls._SCOPE.set(("post", journal.name, loan.name))
        try:
            with patch.object(controls, "require_config", return_value=Doc(due_to_account="Due To")):
                controls.guard_disbursement(ld)
                ld["loan_product"] = "Other"
                with self.assertRaises(Rejected):
                    controls.guard_disbursement(ld)
        finally:
            controls._SCOPE.reset(scope)

    def test_direct_managed_disbursement_product_edit_denied(self):
        doc = Doc(doctype="Loan Disbursement", name="LD", loan_product="New Product",
                  custom_cross_company_funding_journal="JE", against_loan="LOAN")
        doc["meta"] = Mock()
        doc.meta.has_field.return_value = True
        self.f.db.get_value.return_value = Doc(doc, loan_product=None)
        with self.assertRaises(Rejected):
            controls.direct_update_guard(doc)

    def test_legacy_missing_product_record_is_not_accepted(self):
        loan, app, product = self.approved_advance()
        app["custom_loan_product_name"] = "Nonexistent Product"
        with self.assertRaises(KeyError):
            controls.resolve_approved_product(loan, app)

    def test_staging_readiness_rejects_non_administrator(self):
        for user in ("Guest", "finance@example.invalid", "executive@example.invalid"):
            self.f.session.user = user
            with self.subTest(user=user), self.assertRaises(Rejected):
                controls.staging_readiness("LOAN-TEST", "Airtel")
        self.f.get_doc.assert_not_called()

    def test_staging_readiness_rejects_non_staging(self):
        self.f.session.user = "Administrator"
        self.f.local.site = "live.invalid"
        with self.assertRaises(Rejected):
            controls.staging_readiness("LOAN-TEST", "Airtel")
        self.f.get_doc.assert_not_called()

    def test_staging_readiness_is_read_only_and_uses_real_validation_path(self):
        loan, app, product = self.approved_advance()
        self.f.session.user = "Administrator"
        with patch.object(controls, "require_config", return_value=Doc()), \
             patch.object(controls, "expected", return_value=self.moves):
            result = controls.staging_readiness(loan.name, "Airtel")
        self.assertEqual(result["version"], controls.VERSION)
        self.assertEqual(result["product"], product.name)
        self.assertTrue(result["legacy_product_mapping"])
        self.assertFalse(result["active_funding_journal_exists"])
        self.assertFalse(result["submitted_disbursement_exists"])
        self.assertEqual(len(result["expected_gl"]), 4)
        self.f.db.set_value.assert_not_called()
        self.f.db.sql.assert_not_called()

    def test_legacy_submit_uses_native_link_and_does_not_rewrite_source_products(self):
        loan, app, product = self.approved_advance()
        loan["posting_date"] = "2026-12-27"
        updated = Doc(loan, status="Disbursed", disbursed_amount=loan.loan_amount)
        ld = Mock(name="ld")
        ld.name = "LD"
        ld.flags = Doc()
        journal = Doc(name="JE", custom_cross_company_loan=loan.name,
                      custom_gl_approved_by=self.f.session.user, workflow_state="Approved",
                      mode_of_payment="Airtel", posting_date="2026-12-27",
                      cheque_date="2026-12-27", cheque_no="QA-REFERENCE")
        source_get = self.f.get_doc.side_effect
        created = []
        def get_doc(doctype, name=None):
            if isinstance(doctype, dict):
                created.append(doctype)
                return ld
            if doctype == "Loan" and created:
                return updated
            return source_get(doctype, name)
        self.f.get_doc.side_effect = get_doc
        with patch.object(controls, "require_executive"), \
             patch.object(controls, "require_config", return_value=Doc(due_to_account="Due To")), \
             patch.object(controls, "lock_loan"), \
             patch.object(controls, "expected", return_value=self.moves), \
             patch.object(controls, "require_matching_rows"), \
             patch.object(controls, "verify_gl") as verify:
            controls.on_funding_submit(journal)
        self.assertEqual(created[0]["loan_product"], None)
        self.assertEqual(created[0]["disbursement_account"], "Due To")
        self.assertEqual(created[0]["company"], controls.OWNER)
        ld.insert.assert_called_once_with(ignore_permissions=True)
        ld.submit.assert_called_once()
        self.assertEqual(verify.call_count, 2)
        self.f.db.set_value.assert_called_once_with("Loan Application", app.name,
            {"custom_disbursement_reference": "LD", "custom_payment_status": "Disbursed"})
        self.assertIsNone(loan.loan_product)
        self.assertIsNone(app.loan_product)
        self.assertIsNone(controls._SCOPE.get())

    def test_disabled_policy(self):
        with patch.object(controls, "settings", return_value=None), self.assertRaises(Rejected):
            controls.require_config()

    def test_wrong_site(self):
        self.f.local.site = "production.invalid"
        with patch.object(controls, "settings", return_value=Doc(enabled=1)), self.assertRaises(Rejected):
            controls.require_config()

    def test_unprepared_resolver(self):
        with patch.object(controls, "settings", return_value=Doc(enabled=1)), \
             patch.object(controls, "resolver_ready", return_value=False), self.assertRaises(Rejected):
            controls.require_config()

    def production(self):
        # Actual live runtime identity will be verified during readiness.
        site = "production.example.invalid"
        self.f.local.site = site
        self.f.conf = {
            "okavango_finance_gl_approval_enabled": 1,
            "okavango_finance_gl_approval_authorized_site": site,
        }
        self.f.db.exists.return_value = True
        return site

    def test_production_requires_explicit_matching_binding(self):
        site = self.production()
        for binding in (None, "", controls.SITE, "other.invalid"):
            self.f.get_single.return_value = Doc(enabled=1, authorized_site=binding)
            self.assertIsNone(controls.settings())
        cfg = Doc(enabled=1, authorized_site=site)
        self.f.get_single.return_value = cfg
        self.assertIs(controls.settings(), cfg)

    def test_production_default_disabled(self):
        site = self.production()
        self.f.get_single.return_value = Doc(enabled=0, authorized_site=site)
        self.assertIsNone(controls.settings())

    def test_copied_configuration_on_unknown_site_is_inactive(self):
        site = self.production()
        self.f.local.site = "clone.invalid"
        self.f.get_single.return_value = Doc(enabled=1, authorized_site=site)
        self.assertIsNone(controls.settings())
        # Renaming the singleton alone cannot authorize a clone.
        self.f.get_single.return_value = Doc(enabled=1, authorized_site="clone.invalid")
        self.assertIsNone(controls.settings())

    def test_legacy_stage_config_compatibility_no_production_fallback(self):
        self.f.db.exists.return_value = True
        cfg = Doc(enabled=1)
        self.f.get_single.return_value = cfg
        self.assertIs(controls.settings(), cfg)
        self.production()
        self.assertIsNone(controls.settings())

    def test_production_cannot_use_disabled_gl_policy(self):
        site = self.production()
        self.f.conf["okavango_finance_gl_approval_enabled"] = 0
        self.f.get_single.return_value = Doc(enabled=1, authorized_site=site)
        self.assertIsNone(controls.settings())

    def test_configured_route_still_blocks_direct_post_when_gl_disabled(self):
        site = self.production()
        self.f.conf["okavango_finance_gl_approval_enabled"] = 0
        self.f.get_single.return_value = Doc(enabled=1, authorized_site=site)
        self.f.db.get_value.return_value = Doc(company=controls.OWNER, applicant_type="Employee", repay_from_salary=1)
        self.assertIsNone(controls.settings())
        with self.assertRaisesRegex(Rejected, "OFL-funded"):
            controls.guard_disbursement(Doc(against_loan="loan"))

    def test_authorized_production_requires_central_gate(self):
        site = self.production()
        cfg = Doc(enabled=1, authorized_site=site)
        self.f.get_single.return_value = cfg
        gl = Mock()
        with patch.object(controls, "resolver_ready", return_value=True), \
             patch.object(controls, "require_gl_policy", return_value=gl):
            self.assertIs(controls.require_config(), cfg)
            gl._require_site.assert_called_once_with()
            gl._require_site.side_effect = Rejected("GL site denied")
            with self.assertRaisesRegex(Rejected, "GL site denied"):
                controls.require_config()

    def test_settings_non_admin_cannot_enable_or_disable(self):
        site = self.production()
        for enabled in (0, 1):
            with self.assertRaises(Rejected):
                controls.validate_settings(Doc(enabled=enabled, authorized_site=site))

    def test_admin_settings_require_explicit_current_site_and_resolver(self):
        site = self.production()
        self.f.session.user = "Administrator"
        self.f.db.get_single_value.return_value = site
        with patch.object(controls, "require_account_shape") as shape, \
             patch.object(controls, "resolver_ready", return_value=False):
            for binding in (None, controls.SITE, "other.invalid"):
                with self.assertRaises(Rejected):
                    controls.validate_settings(Doc(enabled=1, authorized_site=binding))
            shape.assert_not_called()
            with self.assertRaisesRegex(Rejected, "Prepare"):
                controls.validate_settings(Doc(enabled=1, authorized_site=site))

    def test_admin_settings_validate_accounts_and_existing_gl_policy(self):
        site = self.production()
        self.f.session.user = "Administrator"
        self.f.db.get_single_value.return_value = site
        gl = Mock()
        with patch.object(controls, "require_account_shape") as shape, \
             patch.object(controls, "resolver_ready", return_value=True), \
             patch.object(controls, "require_gl_policy", return_value=gl):
            controls.validate_settings(Doc(enabled=1, authorized_site=site,
                                           due_to_account="Due To", due_from_account="Due From"))
            self.assertEqual(shape.call_count, 2)
            shape.assert_any_call("Due To", controls.OWNER, "Liability")
            shape.assert_any_call("Due From", controls.FUNDER, "Asset")
            gl._require_site.assert_called_once()
            gl._approver_users.assert_called_once()
        self.f.db.set_value.assert_not_called()

    def test_admin_can_disable_and_clear_copied_binding(self):
        self.production()
        self.f.session.user = "Administrator"
        self.f.local.site = "clone.invalid"
        controls.validate_settings(Doc(enabled=0, authorized_site=""))
        self.f.db.set_value.assert_not_called()

    def test_pending_managed_funding_blocks_native_bypass_when_disabled(self):
        self.f.db.get_value.return_value = Doc(company=controls.OWNER, applicant_type="Employee", repay_from_salary=1)
        with patch.object(controls, "configured_settings", return_value=None), \
             patch.object(controls, "lock_loan") as lock, \
             patch.object(controls, "existing_funding", return_value="JE-PENDING") as existing:
            with self.assertRaisesRegex(Rejected, "active managed funding"):
                controls.guard_disbursement(Doc(against_loan="loan"))
            lock.assert_called_once_with("loan")
            existing.assert_called_once_with("loan", current=True)

    def test_paused_unmanaged_oc_advance_remains_native(self):
        self.f.db.get_value.return_value = Doc(company=controls.OWNER, applicant_type="Employee", repay_from_salary=1)
        with patch.object(controls, "configured_settings", return_value=None), \
             patch.object(controls, "lock_loan"), \
             patch.object(controls, "existing_funding", return_value=None):
            controls.guard_disbursement(Doc(against_loan="loan"))
        self.f.throw.assert_not_called()

    def test_cancellation_policy_remains_available_when_funding_paused(self):
        gl = Mock()
        doc = Doc(doctype="Journal Entry", workflow_state="Cancelled")
        with patch.object(controls, "settings", return_value=None), \
             patch.object(controls, "require_gl_policy", return_value=gl), \
             patch.object(controls, "require_config") as funding_gate:
            controls.require_funding_cancellation(doc)
            gl.before_cancel.assert_called_once_with(doc)
            funding_gate.assert_not_called()

    def test_resolver_requires_exact_wrapper_and_event(self):
        script = controls.MARKER + '\nif not doc.get("custom_cross_company_funding_journal"):\n    pass\n'
        source = Doc(script=script, disabled=0, reference_doctype="Loan Disbursement",
                     doctype_event="Before Validate")
        self.f.db.get_value.return_value = source
        self.assertTrue(controls.resolver_ready())
        for key, value in (("script", controls.MARKER + "\npass"), ("disabled", 1),
                           ("reference_doctype", "Journal Entry"), ("doctype_event", "After Submit")):
            self.f.db.get_value.return_value = Doc(source, **{key: value})
            self.assertFalse(controls.resolver_ready())

    def test_production_requires_disabled_binding_save_before_activation(self):
        site = self.production()
        self.f.session.user = "Administrator"
        for previous in (None, controls.SITE):
            self.f.db.get_single_value.return_value = previous
            with self.assertRaisesRegex(Rejected, "disabled before activation"):
                controls.validate_settings(Doc(enabled=1, authorized_site=site))

    def test_active_managed_records_prevent_rebinding(self):
        site = self.production()
        self.f.session.user = "Administrator"
        self.f.db.get_single_value.return_value = controls.SITE
        self.f.get_meta.return_value.has_field.return_value = True
        self.f.db.exists.return_value = True
        with self.assertRaisesRegex(Rejected, "Reconcile active managed"):
            controls.validate_settings(Doc(enabled=0, authorized_site=site))
        self.f.db.exists.return_value = False
        controls.validate_settings(Doc(enabled=0, authorized_site=site))
        self.f.db.set_value.assert_not_called()

    def test_production_rejects_qa_ledgers_and_references(self):
        self.production()
        for value in ("QA Cross Company Due to OFL - OCL", "qa-reference", " QA_test"):
            with self.subTest(value=value):
                with self.assertRaisesRegex(Rejected, "Staging QA"):
                    controls.ledger(value)
                with self.assertRaisesRegex(Rejected, "Staging QA"):
                    controls.reject_duplicate_reference("Airtel", value)
        self.f.db.get_value.assert_not_called()
        self.f.db.sql.assert_not_called()

    def test_staging_qa_names_still_allowed(self):
        controls.reject_staging_qa_value("QA-ROLLBACK-TEST")
        self.f.throw.assert_not_called()

    def test_readiness_denies_non_admin_and_unknown_site(self):
        self.production()
        with self.assertRaises(Rejected):
            controls.site_readiness()
        self.f.session.user = "Administrator"
        self.f.local.site = "clone.invalid"
        with self.assertRaises(Rejected):
            controls.site_readiness()

    def test_pre_activation_readiness_is_read_only(self):
        site = self.production()
        self.f.session.user = "Administrator"
        self.f.get_single.return_value = Doc(enabled=0, authorized_site=site)
        mod = types.ModuleType("okavango_enhancements.finance_gl_approval")
        mod.controls = Mock()
        mod.controls._enabled.return_value = True
        with patch.dict(sys.modules, {mod.__name__: mod}), patch.object(controls, "resolver_ready", return_value=False):
            status = controls.site_readiness()
        self.assertTrue(status["site_binding_valid"])
        self.assertTrue(status["executive_gl_policy_ready"])
        self.assertFalse(status["configured_enabled"])
        self.assertFalse(status["processing_gate_ready"])
        self.f.db.set_value.assert_not_called()
        self.f.db.sql.assert_not_called()

    def test_api_forged_journal(self):
        with self.assertRaises(Rejected):
            controls.guard_journal(Doc(new=True, custom_cross_company_loan="loan"))

    def test_journal_link_removal(self):
        old = Doc(custom_cross_company_loan="loan")
        with self.assertRaises(Rejected):
            controls.guard_journal(Doc(old=old))

    def test_plain_journal_unaffected(self):
        controls.guard_journal(Doc())
        self.f.throw.assert_not_called()

    def test_direct_managed_disbursement_blocked(self):
        with self.assertRaises(Rejected):
            controls.guard_disbursement(Doc(custom_cross_company_funding_journal="JE", against_loan="loan"))

    def test_direct_managed_cancel_blocked(self):
        with self.assertRaises(Rejected):
            controls.protect_managed_ld(Doc(custom_cross_company_funding_journal="JE", against_loan="loan"))

    def test_enabled_oc_employee_direct_disbursement_blocked(self):
        self.f.db.get_value.return_value = Doc(company=controls.OWNER, applicant_type="Employee", repay_from_salary=1)
        with patch.object(controls, "configured_settings", return_value=Doc(enabled=1)), self.assertRaises(Rejected):
            controls.guard_disbursement(Doc(against_loan="loan"))

    def test_disabled_legacy_disbursement_untouched(self):
        with patch.object(controls, "configured_settings", return_value=None):
            controls.guard_disbursement(Doc(against_loan="loan"))
        self.f.throw.assert_not_called()

    def test_ofl_disbursement_untouched(self):
        self.f.db.get_value.return_value = Doc(company=controls.FUNDER, applicant_type="Employee", repay_from_salary=1)
        with patch.object(controls, "configured_settings", return_value=Doc(enabled=1)):
            controls.guard_disbursement(Doc(against_loan="loan"))
        self.f.throw.assert_not_called()

    def test_duplicate_reference_rejected(self):
        # The transaction snapshot is stale, but the current read finds the
        # draft committed by the other transaction while we waited.
        self.f.db.exists.return_value = False
        self.f.db.sql.side_effect = [[("mode",)], [("JE",)]]
        with self.assertRaisesRegex(Rejected, "already assigned"):
            controls.reject_duplicate_reference("mode", "ref")
        self.f.db.exists.assert_not_called()
        calls = self.f.db.sql.call_args_list
        self.assertIn("for update", calls[0].args[0].lower())
        self.assertIn("for update", calls[1].args[0].lower())
        self.assertEqual(calls[1].args[1], (controls.FUNDER, "mode", "ref"))

    def test_reference_current_read_no_conflict(self):
        self.f.db.sql.side_effect = [[("mode",)], []]
        controls.reject_duplicate_reference("mode", "ref", "SELF")
        query, params = self.f.db.sql.call_args.args
        self.assertIn("name!=%s", query)
        self.assertIn("docstatus<2", query)
        self.assertIn("custom_cross_company_loan!=''", query)
        self.assertEqual(params, (controls.FUNDER, "mode", "ref", "SELF"))
        self.f.db.exists.assert_not_called()
        self.f.throw.assert_not_called()

    def test_reference_missing_mode_stops_before_lookup(self):
        self.f.db.sql.return_value = []
        with self.assertRaisesRegex(Rejected, "Payment mode not found"):
            controls.reject_duplicate_reference("missing", "ref")
        self.assertEqual(self.f.db.sql.call_count, 1)

    def test_same_loan_current_read_ignores_stale_snapshot(self):
        self.f.db.exists.return_value = False
        self.f.db.sql.return_value = [("OTHER-JE",)]
        self.assertEqual(controls.existing_funding("LOAN", "SELF", current=True), "OTHER-JE")
        query, params = self.f.db.sql.call_args.args
        self.assertIn("for update", query.lower())
        self.assertIn("custom_cross_company_loan=%s", query)
        self.assertIn("docstatus<2", query)
        self.assertIn("name!=%s", query)
        self.assertEqual(params, ("LOAN", "SELF"))
        self.f.db.exists.assert_not_called()

    def test_same_loan_current_read_no_conflict(self):
        self.f.db.sql.return_value = []
        self.assertIsNone(controls.existing_funding("LOAN", current=True))
        self.assertEqual(self.f.db.sql.call_args.args[1], ("LOAN",))
        self.f.db.exists.assert_not_called()

    def test_gl_exact_and_extra_or_missing_rejected(self):
        rows = [Doc(company=r.company, account=r.account, debit=r.debit, credit=r.credit) for r in self.moves]
        self.f.get_all.return_value = rows[:2]
        controls.verify_gl("Loan Disbursement", "LD", self.moves[:2])
        for wrong in ([], rows[:1], rows, [Doc(company=controls.FUNDER, account="Advance", debit=500, credit=0), rows[1]]):
            with self.subTest(wrong=wrong), self.assertRaises(Rejected):
                self.f.get_all.return_value = wrong
                controls.verify_gl("Loan Disbursement", "LD", self.moves[:2])

    def test_funding_rows_exact(self):
        doc = Doc(company=controls.FUNDER, voucher_type="Journal Entry", multi_currency=0,
                  cheque_no="ref", cheque_date="2026-12-27", posting_date="2026-12-27")
        doc["accounts"] = [Doc(account=r.account, debit=r.debit, credit=r.credit,
                               debit_in_account_currency=r.debit, credit_in_account_currency=r.credit,
                               account_currency="ZMW", exchange_rate=1) for r in self.moves[2:]]
        controls.require_matching_rows(doc, self.moves)
        for field, value in (("company", controls.OWNER), ("cheque_no", ""), ("multi_currency", 1),
                             ("custom_operational_payment_request", "OPR"), ("cheque_date", "2026-12-26")):
            with self.subTest(field=field), self.assertRaises(Rejected):
                controls.require_matching_rows(Doc(doc, **{field: value}), self.moves)
        doc.accounts[1]["credit"] = Decimal(499)
        with self.assertRaises(Rejected):
            controls.require_matching_rows(doc, self.moves)

    def test_approval_delegates_to_central_policy(self):
        doc = Doc(doctype="Journal Entry", owner="finance")
        gl = Mock()
        with patch.object(controls, "require_gl_policy", return_value=gl):
            controls.require_executive(doc)
            gl._require_approver.assert_called_once_with(doc)
            gl.before_cancel.assert_not_called()

    def test_admin_approval_rejection_is_not_bypassed(self):
        self.f.session.user = "Administrator"
        gl = Mock()
        gl._require_approver.side_effect = Rejected("named COO or CEO")
        with patch.object(controls, "require_gl_policy", return_value=gl):
            with self.assertRaisesRegex(Rejected, "named COO or CEO"):
                controls.require_executive(Doc())
            gl.before_cancel.assert_not_called()

    def test_cancellation_delegates_exact_workflow_policy(self):
        gl = Mock()
        doc = Doc(doctype="Journal Entry", workflow_state="Cancelled")
        with patch.object(controls, "require_gl_policy", return_value=gl):
            controls.require_funding_cancellation(doc)
            gl.before_cancel.assert_called_once_with(doc)
            gl._require_approver.assert_not_called()

    def test_cancellation_rejection_precedes_reversal(self):
        gl = Mock()
        gl.before_cancel.side_effect = Rejected("invalid workflow action")
        with patch.object(controls, "require_gl_policy", return_value=gl):
            with self.assertRaisesRegex(Rejected, "invalid workflow action"):
                controls.before_funding_cancel(Doc(custom_cross_company_loan="loan"))
        self.f.db.sql.assert_not_called()
        self.f.db.set_value.assert_not_called()

    def test_disabled_central_policy_blocks_both_actions(self):
        mod = types.ModuleType("okavango_enhancements.finance_gl_approval")
        mod.controls = Mock()
        mod.controls._enabled.return_value = False
        with patch.dict(sys.modules, {mod.__name__: mod}):
            for action in (controls.require_executive, controls.require_funding_cancellation):
                with self.assertRaisesRegex(Rejected, "disabled"):
                    action(Doc())
        mod.controls._require_approver.assert_not_called()
        mod.controls.before_cancel.assert_not_called()

    def test_no_cancel_with_repayment(self):
        self.f.db.exists.return_value = True
        self.f.db.sql.return_value = [("loan",)]
        with patch.object(controls, "require_funding_cancellation"), self.assertRaises(Rejected):
            controls.before_funding_cancel(Doc(custom_cross_company_loan="loan"))

    def test_ordinary_journal_submit_cancel_untouched(self):
        controls.on_funding_submit(Doc())
        controls.before_funding_cancel(Doc())
        controls.after_funding_cancel(Doc())
        self.f.throw.assert_not_called()


if __name__ == "__main__":
    unittest.main()
