import unittest
from unittest.mock import patch
from types import SimpleNamespace

from okavango_enhancements import customer_duplicate_scan as scanner


class Customer(dict):
    __getattr__ = dict.__getitem__


def customer(name, label, phone, **kwargs):
    record = Customer(
        name=name,
        customer_name=label,
        customer_type="Individual",
        tax_id="",
        disabled=0,
        creation="2026-01-01",
        phone_no=phone,
        mobile_no="",
        custom_phone_e164="",
        custom_phone_local="",
    )
    record.update(kwargs)
    return record


class TestDuplicateScanner(unittest.TestCase):

    def run_scan(self, customers):
        with patch.object(scanner, "guard"):
            with patch.object(
                scanner.frappe,
                "get_all",
                return_value=customers,
            ):
                return scanner.scan()

    def test_local_phone(self):
        self.assertEqual(
            scanner.normalize_phone("0971234567"),
            "+260971234567",
        )

    def test_international_phone(self):
        self.assertEqual(
            scanner.normalize_phone("+260 97 1234567"),
            "+260971234567",
        )

    def test_country_code(self):
        self.assertEqual(
            scanner.normalize_phone("260971234567"),
            "+260971234567",
        )

    def test_international_prefix(self):
        self.assertEqual(
            scanner.normalize_phone("00260971234567"),
            "+260971234567",
        )

    def test_invalid_phone(self):
        for value in ("", None, "12345", "abc", "0000000000"):
            self.assertIsNone(
                scanner.normalize_phone(value)
            )

    def test_duplicate_detection(self):
        result = self.run_scan([
            customer("C001", "John Banda", "0971234567"),
            customer("C002", "J Banda", "+260971234567"),
        ])
        self.assertEqual(result["duplicate_groups"], 1)
        self.assertEqual(result["eligible_operations"], 1)

    def test_customer_type_conflict(self):
        result = self.run_scan([
            customer("C001", "John Banda", "0971234567"),
            customer(
                "C002", "Banda Limited", "0971234567",
                customer_type="Company",
            ),
        ])
        self.assertEqual(result["eligible_operations"], 0)
        self.assertEqual(result["review_groups"], 1)

    def test_tax_conflict(self):
        result = self.run_scan([
            customer(
                "C001", "John Banda", "0971234567",
                tax_id="1111111111",
            ),
            customer(
                "C002", "J Banda", "0971234567",
                tax_id="2222222222",
            ),
        ])
        self.assertEqual(result["eligible_operations"], 0)

    def test_conflicting_phone_fields(self):
        result = self.run_scan([
            customer(
                "C001", "John Banda", "0971234567",
                mobile_no="0961234567",
            ),
            customer("C002", "J Banda", "0971234567"),
        ])
        self.assertEqual(result["eligible_operations"], 0)

    def test_prefer_tax_id(self):
        result = self.run_scan([
            customer("C001", "John Banda", "0971234567"),
            customer(
                "C002", "J Banda", "0971234567",
                tax_id="1111111111",
            ),
        ])
        self.assertEqual(
            result["groups"][0]["destination"], "C002"
        )

    def test_prefer_active_customer(self):
        result = self.run_scan([
            customer(
                "C001", "John Banda", "0971234567",
                disabled=1,
            ),
            customer("C002", "J Banda", "0971234567"),
        ])
        self.assertEqual(
            result["groups"][0]["destination"], "C002"
        )

    def test_unrelated_customers(self):
        result = self.run_scan([
            customer("C001", "John Banda", "0971234567"),
            customer("C002", "Peter Banda", "0961234567"),
        ])
        self.assertEqual(result["duplicate_groups"], 0)

    def test_same_name_excluded(self):
        result = self.run_scan([
            customer("C001", "John Banda", "0971234567"),
            customer("C002", "john banda", "0971234567"),
        ])
        self.assertEqual(result["duplicate_groups"], 0)


if __name__ == "__main__":
    unittest.main()
class TestBatchGeneration(unittest.TestCase):

    def setUp(self):
        self.phone = "+260971234567"

        self.group = {
            "phone": self.phone,
            "destination": "KEEP-001",
            "sources": ["SOURCE-001"],
            "customers": [],
            "status": "Candidate",
            "reasons": [],
        }

    def generate(self, groups, approved=None, exists=True):
        if approved is None:
            approved = {
                g["phone"]: {
                    "destination": g["destination"],
                    "sources": list(g["sources"]),
                    "customers": list(g["customers"]),
                }
                for g in groups
            }

        def reject(message, *args, **kwargs):
            raise ValueError(message)

        with (
            patch.object(scanner, "guard"),
            patch.object(
                scanner, "scan",
                return_value={"groups": groups},
            ),
            patch.object(
                scanner.frappe, "db",
                SimpleNamespace(
                    exists=lambda *args: exists
                ),
                create=True,
            ),
            patch.object(
                scanner.frappe, "throw",
                side_effect=reject,
                create=True,
            ),
        ):
            return scanner.generate_batches(
                [g["phone"] for g in groups],
                approved,
            )

    def test_single_batch(self):
        result = self.generate([self.group])

        self.assertEqual(result["total_operations"], 1)
        self.assertEqual(result["total_batches"], 1)

    def test_csv_format(self):
        import csv
        import io

        result = self.generate([self.group])

        rows = list(csv.reader(io.StringIO(
            result["batches"][0]["csv_content"]
        )))

        self.assertEqual(
            rows,
            [["SOURCE-001", "KEEP-001", "1"]],
        )

    def test_exactly_500_operations(self):
        self.group["sources"] = [
            f"SOURCE-{i:04d}" for i in range(500)
        ]

        result = self.generate([self.group])

        self.assertEqual(result["total_batches"], 1)
        self.assertEqual(
            result["batches"][0]["operations"], 500
        )

    def test_split_501_operations(self):
        self.group["sources"] = [
            f"SOURCE-{i:04d}" for i in range(501)
        ]

        result = self.generate([self.group])

        self.assertEqual(result["total_batches"], 2)
        self.assertEqual(
            [b["operations"] for b in result["batches"]],
            [500, 1],
        )

    def test_split_1250_operations(self):
        self.group["sources"] = [
            f"SOURCE-{i:04d}" for i in range(1250)
        ]

        result = self.generate([self.group])

        self.assertEqual(
            [b["operations"] for b in result["batches"]],
            [500, 500, 250],
        )

    def test_review_group_blocked(self):
        self.group["status"] = "Review Required"

        with self.assertRaises(ValueError):
            self.generate([self.group])

    def test_changed_destination_blocked(self):
        approved = {
            self.phone: {
                "destination": "OLD-DESTINATION",
                "sources": ["SOURCE-001"],
                "customers": [],
            }
        }

        with self.assertRaises(ValueError):
            self.generate([self.group], approved)

    def test_changed_sources_blocked(self):
        approved = {
            self.phone: {
                "destination": "KEEP-001",
                "sources": ["OLD-SOURCE"],
                "customers": [],
            }
        }

        with self.assertRaises(ValueError):
            self.generate([self.group], approved)

    def test_repeated_source_blocked(self):
        self.group["sources"] = [
            "SOURCE-001", "SOURCE-001"
        ]

        with self.assertRaises(ValueError):
            self.generate([self.group])

    def test_self_merge_blocked(self):
        self.group["sources"] = ["KEEP-001"]

        with self.assertRaises(ValueError):
            self.generate([self.group])

    def test_missing_customer_blocked(self):
        with self.assertRaises(ValueError):
            self.generate([self.group], exists=False)

    def test_whitespace_id_blocked(self):
        self.group["sources"] = [" SOURCE-001"]

        with self.assertRaises(ValueError):
            self.generate([self.group])

    def test_empty_selection_blocked(self):
        with self.assertRaises(ValueError):
            self.generate([])

    def test_source_destination_overlap_blocked(self):
        second = {
            **self.group,
            "phone": "+260961234567",
            "destination": "SOURCE-001",
            "sources": ["SOURCE-002"],
        }

        with self.assertRaises(ValueError):
            self.generate([self.group, second])
class TestFinalSafetyProtections(TestDuplicateScanner):

    def test_disabled_source_tax_id_protected(self):
        records = [
            customer(
                "KEEP-001", "Customer One", "0971234567"
            ),
            customer(
                "SOURCE-001", "Customer Two", "0971234567",
                disabled=1,
                tax_id="1000000001",
            ),
        ]

        result = self.run_scan(records)
        group = result["groups"][0]

        self.assertEqual(group["status"], "Review Required")
        self.assertIn(
            "Destination missing source Tax ID",
            group["reasons"],
        )


class TestModifiedApprovalProtection(TestBatchGeneration):

    def test_modified_customer_blocked(self):
        self.group["customers"] = [
            {
                "id": "KEEP-001",
                "modified": "2026-12-18 10:00:00",
            }
        ]

        approved = {
            self.phone: {
                "destination": self.group["destination"],
                "sources": list(self.group["sources"]),
                "customers": [
                    {
                        "id": "KEEP-001",
                        "modified": "2026-12-18 09:00:00",
                    }
                ],
            }
        }

        with self.assertRaises(ValueError):
            self.generate([self.group], approved=approved)