# Backend/test_core.py
# Run from the repository root: python -m unittest discover -s Backend

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from extraction import llm_parse_invoice, parse_invoice
from Validation_engine import (
    run_full_validation, validate_date, validate_gstin_format, validate_line_totals,
    validate_math, validate_state,
)


class ValidationTests(unittest.TestCase):
    def test_valid_gstin(self):
        self.assertEqual(validate_gstin_format("07OUJBO9188U1Z4"), [])

    def test_bad_gstin_checksum(self):
        self.assertTrue(validate_gstin_format("07OUJBO9188U1Z5"))

    def test_date(self):
        self.assertEqual(validate_date("31-03-2026"), [])
        self.assertTrue(validate_date("2026-03-31"))
        self.assertTrue(validate_date("UNKNOWN"))

    def test_math(self):
        self.assertEqual(validate_math(100, 9, 9, 0, 118), [])
        self.assertTrue(validate_math(100, 9, 9, 0, 120))

    def test_intra_state(self):
        self.assertEqual(validate_state("07OUJBO9188U1Z4", "07", 90, 90, 0), [])

    def test_inter_state(self):
        self.assertEqual(validate_state("07OUJBO9188U1Z4", "27", 0, 0, 180), [])
        self.assertTrue(validate_state("07OUJBO9188U1Z4", "27", 90, 90, 0))

    def test_line_totals(self):
        items = [{"quantity": 2, "rate": 500}, {"quantity": 1, "rate": 250}]
        self.assertEqual(validate_line_totals(1250, items), [])
        self.assertTrue(validate_line_totals(1200, items))

    def test_missing_invoice_and_vendor_flagged(self):
        report = run_full_validation({
            "invoice_no": "UNKNOWN", "date": "31-03-2026", "vendor_name": "UNKNOWN",
            "gstin": "07OUJBO9188U1Z4", "place_of_supply": "07",
            "taxable_value": 100, "cgst": 9, "sgst": 9, "igst": 0,
            "total": 118, "line_items": [],
        }, 1, "2026-27", None)
        self.assertFalse(report["is_valid"])
        self.assertTrue(any("invoice number" in error for error in report["errors"]))
        self.assertTrue(any("vendor name" in error for error in report["errors"]))


class ExtractionTests(unittest.TestCase):
    TEXT = """TAX INVOICE: INV-5017
Date: 15-07-2026
Vendor: Nadkarni, Pall and Rama
GSTIN: 07OUJBO9188U1Z4
Place of Supply: 27
Item | Qty | Rate
Widget | 5 | 2400
Taxable Value: 12,000.00
CGST: 0.00 | SGST: 0.00 | IGST: 1,440.00
TOTAL: 13,440.00
"""

    def test_parse_header_and_lines(self):
        data = parse_invoice(self.TEXT)
        self.assertEqual(data.invoice_no, "INV-5017")
        self.assertEqual(data.date, "15-07-2026")
        self.assertEqual(data.gstin, "07OUJBO9188U1Z4")
        self.assertEqual(data.place_of_supply, "27")
        self.assertEqual(data.total, 13440.0)
        self.assertEqual(len(data.line_items), 1)
        self.assertEqual(data.line_items[0].amount, 12000.0)

    def test_missing_gstin_becomes_unknown(self):
        data = parse_invoice("TAX INVOICE: INV-1\nDate: 01-04-2026\nTotal: 100")
        self.assertEqual(data.gstin, "UNKNOWN")

    def test_second_layout(self):
        text = """Tax Invoice
Invoice Serial No. 9248
Invoice Date 03-04-2026
Supplier Name Buch, Pall and Gole
Supplier GSTIN 27VAPQO4337K1ZX
Description | Quantity | Unit Price
Nulla Fugiat | 1 | 275
Qui Recusandae | 1 | 1250
Cupiditate Inventore | 2 | 960
Amount Before Tax 3,445.00
Central Tax 206.70
State Tax 206.70
Integrated Tax 0.00
Net Amount Payable 3,858.40
"""
        data = parse_invoice(text)
        self.assertEqual(data.invoice_no, "INV-9248")
        self.assertEqual(data.vendor_name, "Buch, Pall and Gole")
        self.assertEqual(data.taxable_value, 3445.0)
        self.assertEqual(data.cgst, 206.70)
        self.assertEqual(data.sgst, 206.70)
        self.assertEqual(data.total, 3858.40)

    def test_ocr_amount_with_trailing_zero(self):
        text = "Taxable Value: 32,400.00\nCGST: 1,944.00  |  SGST: 1,944.00 0.00\nTOTAL: 36,288.00"
        data = parse_invoice(text)
        self.assertEqual(data.cgst, 1944.0)
        self.assertEqual(data.sgst, 1944.0)
        self.assertEqual(data.total, 36288.0)

    def test_llm_disabled_by_default(self):
        with patch.dict(os.environ, {"LLM_EXTRACTION": ""}, clear=False):
            self.assertIsNone(llm_parse_invoice("TAX INVOICE: INV-1"))

    def test_full_validation_without_database(self):
        data = parse_invoice(self.TEXT)
        report = run_full_validation(data.model_dump(), 1, "2026-27", None)
        self.assertTrue(report["is_valid"], report["errors"])


if __name__ == "__main__":
    unittest.main()
