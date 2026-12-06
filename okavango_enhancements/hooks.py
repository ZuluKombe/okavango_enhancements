from . import __version__ as app_version

app_name = "okavango_enhancements"
app_title = "Okavango Enhancements"
app_publisher = "Bantoo"
app_description = "Custom scripts for Okavango"
app_email = "devs@thebantoo.com"
app_license = "MIT"

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
# app_include_css = "/assets/okavango_enhancements/css/okavango_enhancements.css"
# app_include_js = "/assets/okavango_enhancements/js/okavango_enhancements.js"

# include js, css files in header of web template
# web_include_css = "/assets/okavango_enhancements/css/okavango_enhancements.css"
# web_include_js = "/assets/okavango_enhancements/js/okavango_enhancements.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "okavango_enhancements/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
# doctype_js = {"doctype" : "public/js/doctype.js"}
# doctype_list_js = {"doctype" : "public/js/doctype_list.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}


# doctype_js = {"Sales Invoice" : "/public/js/scripts/sales_invoice.js"}

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
#	"Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# Jinja
# ----------

# add methods and filters to jinja environment
# jinja = {
#	"methods": "okavango_enhancements.utils.jinja_methods",
#	"filters": "okavango_enhancements.utils.jinja_filters"
# }

# Installation
# ------------

# before_install = "okavango_enhancements.install.before_install"
# after_install = "okavango_enhancements.install.after_install"

# Uninstallation
# ------------

# before_uninstall = "okavango_enhancements.uninstall.before_uninstall"
# after_uninstall = "okavango_enhancements.uninstall.after_uninstall"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "okavango_enhancements.notifications.get_notification_config"

# Permissions
# -----------
# Permissions evaluated in scripted ways

# permission_query_conditions = {
#	"Event": "frappe.desk.doctype.event.event.get_permission_query_conditions",
# }
#
# has_permission = {
#	"Event": "frappe.desk.doctype.event.event.has_permission",
# }

# DocType Class
# ---------------
# Override standard doctype classes

# override_doctype_class = {
#	"ToDo": "custom_app.overrides.CustomToDo"
# }

# override_doctype_class = {
# 	"Sales Invoice": "okavango_enhancements.overrides.sales_invoice.CustomSalesInvoice"
# }

# override_whitelisted_methods = {
# 	"erpnext.stock.doctype.batch.batch.get_batch_no": "okavango_enhancements.app.get_single_batch_no"
# }
# Document Events
# ---------------
# Hook on document methods and events

# doc_events = {
#	"*": {
#		"on_update": "method",
#		"on_cancel": "method",
#		"on_trash": "method"
#	}
# }

# Scheduled Tasks
# ---------------

# scheduler_events = {
#	"all": [
#		"okavango_enhancements.tasks.all"
#	],
#	"daily": [
#		"okavango_enhancements.tasks.daily"
#	],
#	"hourly": [
#		"okavango_enhancements.tasks.hourly"
#	],
#	"weekly": [
#		"okavango_enhancements.tasks.weekly"
#	],
#	"monthly": [
#		"okavango_enhancements.tasks.monthly"
#	],
# }

# Testing
# -------

# before_tests = "okavango_enhancements.install.before_tests"

# Overriding Methods
# ------------------------------
#
# override_whitelisted_methods = {
#	"frappe.desk.doctype.event.event.get_events": "okavango_enhancements.event.get_events"
# }
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
#	"Task": "okavango_enhancements.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]


# User Data Protection
# --------------------

# user_data_fields = [
#	{
#		"doctype": "{doctype_1}",
#		"filter_by": "{filter_by}",
#		"redact_fields": ["{field_1}", "{field_2}"],
#		"partial": 1,
#	},
#	{
#		"doctype": "{doctype_2}",
#		"filter_by": "{filter_by}",
#		"partial": 1,
#	},
#	{
#		"doctype": "{doctype_3}",
#		"strict": False,
#	},
#	{
#		"doctype": "{doctype_4}"
#	}
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
#	"okavango_enhancements.auth.validate"
# ]


# ----------------------------------------------------------
# Operational Payment Request - accounting and validation
# ----------------------------------------------------------

override_doctype_class = {
    "Work Order": "okavango_enhancements.job_card_control.overrides.OkavangoWorkOrder",
    "Stock Entry": "okavango_enhancements.job_card_control.overrides.OkavangoStockEntry",
}

doc_events = {
    "Job Card": {
        "before_insert": "okavango_enhancements.job_card_control.overrides.block_new_job_cards",
    },
    "Journal Entry": {
        "validate": "okavango_enhancements.operational_payment.controls.validate_journal_entry",
        "before_submit": "okavango_enhancements.operational_payment.controls.validate_journal_entry",
        "after_insert": "okavango_enhancements.operational_payment.controls.after_insert_journal_entry",
        "on_update": "okavango_enhancements.operational_payment.controls.on_update_journal_entry",
        "before_cancel": "okavango_enhancements.operational_payment.controls.before_cancel_journal_entry",
        "on_cancel": "okavango_enhancements.operational_payment.controls.on_cancel_journal_entry",
        "on_trash": "okavango_enhancements.operational_payment.controls.on_trash_journal_entry",
    },
    "Operational Payment Request": {
        "validate": "okavango_enhancements.operational_payment.controls.validate_operational_payment_request",
        "before_submit": "okavango_enhancements.operational_payment.controls.before_submit_operational_request",
        "before_update_after_submit": "okavango_enhancements.operational_payment.controls.before_update_after_submit_operational_request",
    },
}


# ----------------------------------------------------------
# Operational Payment Request - selected fixtures only
# ----------------------------------------------------------

fixtures = [
    {
        "dt": "Role",
        "filters": [
            ["name", "in", [
                "Operational Payment Requester",
                "Operational Payment Approver",
                "Operational Payment Finance",
            ]]
        ],
    },
    {
        "dt": "Custom Field",
        "filters": [
            ["dt", "=", "Journal Entry"],
            ["fieldname", "in", [
                "custom_operational_payment_request",
                "custom_customer_order_reference",
            ]],
        ],
    },
    # Workflow and Client Script are seeded on first installation only.
]

# OPR-specific workflow dependencies.
# Draft, Pending Approval and Paid are included; Approved is excluded.
fixtures.extend([
    {
        "dt": "Workflow State",
        "filters": [["name", "in", ["Draft", "Pending Approval", "Paid"]]],
    },
    {
        "dt": "Workflow Action Master",
        "filters": [["name", "in", [
            "Approve Operational Payment",
            "Mark Operational Payment Paid",
            "Reopen Operational Payment for Correction",
            "Return Operational Payment to Draft",
            "Send Operational Payment for Approval",
        ]]],
    },
])


# Install initial OPR workflow and Client Script after fixture synchronization.
# This hook does not run during ordinary site migrations.
after_sync = "okavango_enhancements.operational_payment.install.seed_opr_defaults"


# ==========================================================
# OKAVANGO MATERIAL REQUEST AUTOMATIC STOCK POSTING
# Feature-flagged; does not replace existing OPR handlers.
# ==========================================================

def _register_material_request_hook(doctype, event, handler):
    current = doc_events.setdefault(doctype, {})
    existing = current.get(event)

    if not existing:
        current[event] = handler
    elif isinstance(existing, (list, tuple)):
        if handler not in existing:
            current[event] = list(existing) + [handler]
    elif existing != handler:
        current[event] = [existing, handler]


_register_material_request_hook(
    "Material Request",
    "on_submit",
    "okavango_enhancements.automatic_material_issue.on_material_request_submit",
)

_register_material_request_hook(
    "Material Request",
    "before_cancel",
    "okavango_enhancements.automatic_material_issue.before_material_request_cancel",
)

_register_material_request_hook(
    "Stock Entry",
    "before_cancel",
    "okavango_enhancements.automatic_material_issue.before_automatic_stock_entry_cancel",
)

# Material Request approval status indicators
doctype_list_js = {
    **globals().get("doctype_list_js", {}),
    "Material Request": "public/js/material_request_list.js",
}

# END OKAVANGO MATERIAL REQUEST AUTOMATION


# OKAVANGO_GL_APPROVAL_BEGIN
# INSERT into EXISTING okavango_enhancements/hooks.py.
# Preserve the current doc_events dictionary and all OPR/MR hooks.
# Add this below their registrations (never assign a second doc_events = {})

def _register_finance_gl_hook(doctype, event, handler):
    current = doc_events.setdefault(doctype, {})
    existing = current.get(event)
    if not existing:
        current[event] = handler
    elif isinstance(existing, (list, tuple)):
        if handler not in existing:
            current[event] = list(existing) + [handler]
    elif existing != handler:
        current[event] = [existing, handler]


for _doctype in ("Payment Entry", "Journal Entry"):
    for _event, _function in (
        ("validate", "validate"),
        ("before_submit", "before_submit"),
        ("before_cancel", "before_cancel"),
        ("before_update_after_submit", "before_update_after_submit"),
        ("on_update", "on_update"),
    ):
        _register_finance_gl_hook(
            _doctype, _event,
            "okavango_enhancements.finance_gl_approval.controls." + _function,
        )
_register_finance_gl_hook(
    "Expense Entry",
    "validate",
    "okavango_enhancements.finance_gl_approval.controls.expense_validate_return",
)
_register_finance_gl_hook(
    "Expense Entry",
    "on_update",
    "okavango_enhancements.finance_gl_approval.controls.expense_on_update",
)
_register_finance_gl_hook(
    "Expense Entry",
    "before_submit",
    "okavango_enhancements.finance_gl_approval.controls.expense_before_submit",
)
_register_finance_gl_hook(
    "Expense Entry",
    "before_update_after_submit",
    "okavango_enhancements.finance_gl_approval.controls.expense_before_update_after_submit",
)
_register_finance_gl_hook(
    "Expense Entry",
    "before_cancel",
    "okavango_enhancements.finance_gl_approval.controls.expense_before_cancel",
)

# OKAVANGO_GL_APPROVAL_END


# Okavango Material Request diagnostic - read only.
# Preserve other DocType JavaScript registrations.
doctype_js = {
    **globals().get("doctype_js", {}),
    "Journal Entry": "public/js/opr_journal_cost_center.js",
    "Material Request": "public/js/material_request_status_console.js",
    "Stock Entry": "public/js/material_request_status_console.js",
}
