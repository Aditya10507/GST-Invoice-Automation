# Datasets/evaluate.py
# Compares the parser and validation rules with expected.json.
# Usage: python Datasets/evaluate.py [--ocr]

import json
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR.parent / "Backend"))

from extraction import parse_invoice, read_document  # noqa: E402
from Validation_engine import run_full_validation  # noqa: E402

FIELDS = ["invoice_no", "date", "vendor_name", "gstin", "taxable_value",
          "cgst", "sgst", "igst", "total"]
NUMERIC = {"taxable_value", "cgst", "sgst", "igst", "total"}


def matches(expected, actual, field: str) -> bool:
    if field == "vendor_name":
        return str(expected).strip().lower() == str(actual).strip().lower()
    if field in NUMERIC:
        return abs(float(expected or 0) - float(actual or 0)) < 0.01
    return str(expected) == str(actual)


def main():
    include_ocr = "--ocr" in sys.argv
    manifest = json.loads((BASE_DIR / "expected.json").read_text(encoding="utf-8"))
    field_ok = {field: 0 for field in FIELDS}
    compared = status_ok = status_checked = 0
    failures = []

    for record in manifest["files"]:
        path = "pdf_text" if record["extraction_path"] == "pdf_text" else "ocr"
        if path == "ocr" and not include_ocr:
            continue
        if not record["expected_extraction"]:
            continue

        source = BASE_DIR / record["text_file"]
        text = source.read_text(encoding="utf-8") if path == "pdf_text" else read_document(BASE_DIR / record["file"])
        data = parse_invoice(text)
        compared += 1

        for field in FIELDS:
            if matches(record["expected_extraction"][field], getattr(data, field), field):
                field_ok[field] += 1
            else:
                failures.append((record["file"], field, getattr(data, field), record["expected_extraction"][field]))

        # Duplicate detection needs a live database, so it is skipped here.
        if record["scenario"] != "duplicate":
            report = run_full_validation(data.model_dump(), 0, record["expected_financial_year"], None)
            status_checked += 1
            if report["status"] == record["expected_validation"]["status"]:
                status_ok += 1
            else:
                failures.append((record["file"], "status", report["status"], record["expected_validation"]["status"]))

    print(f"Compared {compared} invoices ({'PDF text + OCR' if include_ocr else 'PDF text only'}).")
    for field in FIELDS:
        percent = field_ok[field] / compared * 100 if compared else 0
        print(f"  {field:15} {field_ok[field]:3}/{compared:<3} {percent:5.1f}%")
    if status_checked:
        print(f"  validation      {status_ok:3}/{status_checked:<3} {status_ok / status_checked * 100:5.1f}% (duplicates excluded)")
    print(f"Mismatches: {len(failures)}")
    for failure in failures[:20]:
        print(" ", failure)


if __name__ == "__main__":
    main()
