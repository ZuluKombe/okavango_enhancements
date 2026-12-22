import ast
import unittest
from pathlib import Path
from types import SimpleNamespace

class PermissionDenied(Exception):
    pass

class ValidationError(Exception):
    pass

class FakeFrappe:
    def __init__(self):
        self.allowed = set()
        self.calls = []
        self.item = SimpleNamespace(
            disabled=0, is_stock_item=1
        )

    def get_doc(self, doctype, code):
        return self.item

    def has_permission(self, doctype, ptype, doc, user=None):
        self.calls.append((doctype, ptype, user))
        return ptype in self.allowed

    def throw(self, message):
        raise ValidationError(message)

class TestIMRPermission(unittest.TestCase):

    def setUp(self):
        self.frappe = FakeFrappe()
        path = Path(__file__).with_name("service.py")
        tree = ast.parse(path.read_text(encoding="utf-8"))

        function = next(
            n for n in tree.body
            if isinstance(n, ast.FunctionDef)
            and n.name == "eligible_item"
        )

        def deny(message):
            raise PermissionDenied(message)

        namespace = {
            "frappe": self.frappe,
            "cint": int,
            "deny": deny
        }

        module = ast.Module(
            body=[function], type_ignores=[]
        )

        exec(compile(module, str(path), "exec"), namespace)
        self.eligible = namespace["eligible_item"]

    def test_select_permission(self):
        self.frappe.allowed = {"select"}
        self.assertIs(
            self.eligible("ITEM-001", "requester"),
            self.frappe.item
        )

    def test_read_permission(self):
        self.frappe.allowed = {"read"}
        self.assertIs(
            self.eligible("ITEM-001", "requester"),
            self.frappe.item
        )

    def test_both_permissions(self):
        self.frappe.allowed = {"select", "read"}
        self.assertIs(
            self.eligible("ITEM-001", "requester"),
            self.frappe.item
        )

    def test_unauthorized_access(self):
        with self.assertRaises(PermissionDenied):
            self.eligible("ITEM-001", "unauthorized")

    def test_disabled_item(self):
        self.frappe.allowed = {"read"}
        self.frappe.item.disabled = 1
        with self.assertRaises(ValidationError):
            self.eligible("ITEM-001", "requester")

    def test_non_stock_item(self):
        self.frappe.allowed = {"read"}
        self.frappe.item.is_stock_item = 0
        with self.assertRaises(ValidationError):
            self.eligible("ITEM-001", "requester")

    def test_missing_item_code(self):
        with self.assertRaises(ValidationError):
            self.eligible("", "requester")

    def test_correct_user_forwarded(self):
        self.frappe.allowed = {"read"}
        self.eligible("ITEM-001", "requester")
        self.assertEqual(
            self.frappe.calls,
            [
                ("Item", "select", "requester"),
                ("Item", "read", "requester")
            ]
        )

if __name__ == "__main__":
    unittest.main(verbosity=2)

