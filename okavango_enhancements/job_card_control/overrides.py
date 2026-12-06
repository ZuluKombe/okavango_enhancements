import frappe
from frappe.utils import cint

from erpnext.manufacturing.doctype.work_order.work_order import WorkOrder
from erpnext.stock.doctype.stock_entry.stock_entry import StockEntry

from okavango_enhancements.job_card_control.control import job_cards_enabled


class OkavangoWorkOrder(WorkOrder):
    def create_job_card(self):
        if not job_cards_enabled():
            return
        return super().create_job_card()


class OkavangoStockEntry(StockEntry):
    def check_if_operations_completed(self):
        if self.purpose != "Manufacture" or job_cards_enabled():
            return super().check_if_operations_completed()

        if self.work_order:
            wo = frappe.db.get_value(
                "Work Order",
                self.work_order,
                ["transfer_material_against", "skip_transfer"],
                as_dict=True,
            )

            if wo and wo.transfer_material_against == "Job Card" and not cint(wo.skip_transfer):
                frappe.throw(
                    "This Work Order transfers materials against Job Cards. "
                    "Review its material-transfer configuration and reconciliation "
                    "before manufacturing without Job Cards."
                )

        return None


def block_new_job_cards(doc, method=None):
    if not job_cards_enabled():
        frappe.throw(
            "Job Card creation is suspended by Okavango Manufacturing Settings."
        )
