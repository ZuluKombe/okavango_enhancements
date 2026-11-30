// Okavango Material Request automatic posting diagnostic.
// Read-only: no stock or accounting transactions.

(function () {
    const roles = frappe.user_roles || [];
    const allowed = (
        frappe.session.user === "Administrator" ||
        roles.includes("System Manager") ||
        roles.includes("COO Approver")
    );

    if (!allowed) return;

    function checkStatus(frm) {
        frappe.call({
            method:
                "okavango_enhancements.automatic_material_issue." +
                "get_feature_console_status",

            callback(r) {
                const status = r.message || {};
                const ready = status.ready_for_controlled_test;

                console.info(
                    "[OKAVANGO MR AUTO POSTING] " +
                    frm.doctype + ": " +
                    (ready
                        ? "ENABLED - CONFIGURATION CHECKS PASSED"
                        : "NOT READY / DISABLED"),
                    status
                );
            },

            error() {
                console.warn(
                    "[OKAVANGO MR AUTO POSTING] " +
                    frm.doctype +
                    ": Server diagnostic unavailable"
                );
            }
        });
    }

    ["Material Request", "Stock Entry"].forEach(doctype => {
        frappe.ui.form.on(doctype, {
            refresh(frm) {
                checkStatus(frm);
            }
        });
    });
})();
