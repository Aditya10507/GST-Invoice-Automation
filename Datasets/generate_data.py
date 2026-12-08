# Datasets/generate_data.py
#
# Builds the test dataset for the GST Invoice Inbox:
#   synthetic_invoices/<client>/<category>/...  the files to upload
#   extracted_text/<client>/<category>/...txt   real text taken from each PDF
#   expected.json                               ground truth for every file
#
# The run is deterministic: the same seed always produces the same dataset.

import json
import random
import shutil
from datetime import date
from pathlib import Path

import fitz  # PyMuPDF
from faker import Faker
from fpdf import FPDF
from PIL import Image, ImageEnhance, ImageFilter

SEED = 20261206
BASE_DIR = Path(__file__).resolve().parent
DATASET_DIR = BASE_DIR / "synthetic_invoices"
TEXT_DIR = BASE_DIR / "extracted_text"
MANIFEST_PATH = BASE_DIR / "expected.json"

VALID_CATEGORY = "valid"
INVALID_CATEGORY = "invalid"
EDGE_CATEGORY = "edge_cases"
MALFORMED_CATEGORY = "malformed"

# Folder names match the client names seeded in the app.
CLIENTS = ["Sharma Traders", "Default CA Client"]

fake = Faker("en_IN")
fake.seed_instance(SEED)
rng = random.Random(SEED)


# ==========================================
# BLOCK 1: GSTIN Helpers
# ==========================================
def calculate_gstin_checksum(first_14_chars: str) -> str:
    """Calculates the correct 15th character for a given 14-character GSTIN base."""
    char_map = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    weights = [2, 1, 2, 1, 2, 1, 2, 1, 2, 1, 2, 1, 2, 1]

    total_sum = 0
    for i in range(14):
        total_sum += char_map.index(first_14_chars[i].upper()) * weights[i]

    return char_map[(36 - (total_sum % 36)) % 36]


def make_gstin(state_code: str) -> str:
    """Builds a GSTIN with a valid checksum, e.g. 27ABCDE1234F1Z5."""
    letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    pan = (
        "".join(rng.choice(letters) for _ in range(5))
        + f"{rng.randint(1000, 9999)}"
        + rng.choice(letters)
    )
    base = f"{state_code}{pan}1Z"
    return base + calculate_gstin_checksum(base)


# ==========================================
# BLOCK 2: Invoice Data
# ==========================================
STATE_CODES = ["07", "09", "19", "24", "27", "29", "33", "36"]


def build_items():
    items = []
    for _ in range(rng.randint(1, 3)):
        items.append({
            "desc": f"{fake.word().title()} {fake.word().title()}",
            "qty": rng.randint(1, 10),
            "rate": rng.choice([150, 275, 480, 960, 1250, 2400, 3600, 4800]),
        })
    return items


def build_invoice(scenario: str) -> dict:
    """Creates one invoice's data. The scenario decides which defect is planted."""
    items = build_items()
    taxable_value = round(sum(i["qty"] * i["rate"] for i in items), 2)
    is_intra_state = rng.choice([True, False])
    tax_rate = rng.choice([0.05, 0.12, 0.18])

    data = {
        "invoice_no": f"INV-{rng.randint(1000, 9999)}",
        "date": fake.date_between_dates(
            date_start=date(2026, 4, 1), date_end=date(2026, 12, 5)
        ).strftime("%d-%m-%Y"),
        "vendor_name": fake.company(),
        "gstin": make_gstin(rng.choice(STATE_CODES)),
        "items": items,
        "taxable_value": taxable_value,
        "cgst": 0.0,
        "sgst": 0.0,
        "igst": 0.0,
        "total": 0.0,
        "is_intra_state": is_intra_state,
        "scenario": scenario,
        "rules": [],          # validation rules this file is expected to fail
        "note": "",
    }

    if is_intra_state:
        data["cgst"] = round(taxable_value * tax_rate / 2, 2)
        data["sgst"] = data["cgst"]
    else:
        data["igst"] = round(taxable_value * tax_rate, 2)
    data["total"] = round(taxable_value + data["cgst"] + data["sgst"] + data["igst"], 2)

    # --- PLANT THE DEFECT FOR THIS SCENARIO ---
    if scenario == "invalid_gstin":
        data["gstin"] = data["gstin"][:-1] + ("X" if data["gstin"][-1] != "X" else "Y")
        data["rules"] = ["gstin_format"]
        data["note"] = "Last GSTIN character replaced, so the checksum is wrong."

    elif scenario == "tax_split_both":
        data["igst"] = round(taxable_value * 0.18, 2)
        data["cgst"] = round(taxable_value * 0.09, 2)
        data["sgst"] = data["cgst"]
        data["total"] = round(taxable_value + data["cgst"] + data["sgst"] + data["igst"], 2)
        data["rules"] = ["tax_split"]
        data["note"] = "Invoice carries IGST together with CGST/SGST."

    elif scenario == "cgst_sgst_mismatch":
        # Intra-state only, so the file fails on the split and nothing else.
        data["igst"] = 0.0
        data["cgst"] = round(data["taxable_value"] * 0.09, 2)
        data["sgst"] = round(data["cgst"] + rng.randint(50, 500), 2)
        data["total"] = round(taxable_value + data["cgst"] + data["sgst"], 2)
        data["rules"] = ["cgst_sgst_mismatch"]
        data["note"] = "CGST and SGST differ by more than 5 paise."

    elif scenario == "math_error":
        data["total"] = round(data["total"] + rng.randint(50, 500), 2)
        data["rules"] = ["math_total"]
        data["note"] = "Printed total is not taxable value plus taxes."

    elif scenario == "multiple_errors":
        data["gstin"] = data["gstin"][:-1] + ("X" if data["gstin"][-1] != "X" else "Y")
        data["total"] = round(data["total"] + rng.randint(100, 900), 2)
        data["rules"] = ["gstin_format", "math_total"]
        data["note"] = "Wrong GSTIN checksum and wrong total in the same file."

    elif scenario == "fy_boundary_march":
        data["date"] = "31-03-2026"
        data["note"] = "31 March 2026, so it belongs to financial year 2025-26."

    elif scenario == "fy_boundary_april":
        data["date"] = "01-04-2026"
        data["note"] = "1 April 2026, so it belongs to financial year 2026-27."

    elif scenario == "large_amount":
        data["items"] = [{"desc": "Machinery Unit", "qty": 25, "rate": 485000}]
        data["taxable_value"] = 12125000.0
        data["cgst"] = round(data["taxable_value"] * 0.09, 2) if is_intra_state else 0.0
        data["sgst"] = data["cgst"]
        data["igst"] = round(data["taxable_value"] * 0.18, 2) if not is_intra_state else 0.0
        data["total"] = round(
            data["taxable_value"] + data["cgst"] + data["sgst"] + data["igst"], 2
        )
        data["note"] = "Crore-level amounts printed with thousands separators."

    elif scenario == "exempt":
        data["items"] = [{"desc": "Books", "qty": 3, "rate": 250}]
        data["taxable_value"] = 750.0
        data["cgst"] = data["sgst"] = data["igst"] = 0.0
        data["total"] = 750.0
        data["note"] = "Exempt supply: no tax charged."

    elif scenario == "missing_gstin":
        data["gstin"] = ""
        data["rules"] = ["gstin_format"]
        data["note"] = "No GSTIN line, so the parser returns UNKNOWN."

    return data


# ==========================================
# BLOCK 3: PDF Layouts
# ==========================================
def sanitize_for_pdf(text: str) -> str:
    """Removes characters that the standard PDF fonts cannot print."""
    if not text:
        return ""
    text = text.replace("\u2019", "'").replace("\u2018", "'")
    text = text.replace("\u201c", '"').replace("\u201d", '"')
    return text.encode("latin-1", "ignore").decode("latin-1")


def clip(text: str, limit: int) -> str:
    text = sanitize_for_pdf(text)
    return text if len(text) <= limit else text[:limit].rstrip()


def standard_lines(data: dict) -> list:
    """The layout the current parser is written for."""
    lines = [
        f"TAX INVOICE: {data['invoice_no']}",
        f"Date: {data['date']}",
        f"Vendor: {clip(data['vendor_name'], 40)}",
        f"GSTIN: {data['gstin']}",
        "Item | Qty | Rate",
    ]
    for item in data["items"]:
        lines.append(f"{clip(item['desc'], 25)} | {item['qty']} | {item['rate']}")
    lines += [
        f"Taxable Value: {data['taxable_value']:,.2f}",
        f"CGST: {data['cgst']:,.2f} | SGST: {data['sgst']:,.2f} | IGST: {data['igst']:,.2f}",
        f"TOTAL: {data['total']:,.2f}",
    ]
    return lines


def missing_gstin_lines(data: dict) -> list:
    """Same layout, but the GSTIN row is left out."""
    return [line for line in standard_lines(data) if not line.startswith("GSTIN:")]


def alt_layout_lines(data: dict) -> list:
    """A realistic layout the current parser was never written for."""
    lines = [
        "Tax Invoice",
        f"Invoice Serial No. {data['invoice_no'].replace('INV-', '')}",
        f"Invoice Date {data['date']}",
        f"Supplier Name {clip(data['vendor_name'], 40)}",
        f"Supplier GSTIN {data['gstin']}",
        "Description | Quantity | Unit Price",
    ]
    for item in data["items"]:
        lines.append(f"{clip(item['desc'], 25)} | {item['qty']} | {item['rate']}")
    lines += [
        f"Amount Before Tax {data['taxable_value']:,.2f}",
        f"Central Tax {data['cgst']:,.2f}",
        f"State Tax {data['sgst']:,.2f}",
        f"Integrated Tax {data['igst']:,.2f}",
        f"Net Amount Payable {data['total']:,.2f}",
    ]
    return lines


def write_pdf(lines: list, path: Path):
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=12)
    for line in lines:
        pdf.cell(0, 10, line, ln=True)
    pdf.output(str(path))


def write_text_dump(pdf_path: Path, txt_path: Path):
    """Saves the text the PDF really contains, exactly as PyMuPDF returns it."""
    txt_path.parent.mkdir(parents=True, exist_ok=True)
    with fitz.open(str(pdf_path)) as doc:
        text = "\n".join(page.get_text() for page in doc)
    txt_path.write_text(text, encoding="utf-8")


def create_scan(pdf_path: Path, img_path: Path):
    """Renders a PDF to a noisy, slightly skewed photo."""
    with fitz.open(str(pdf_path)) as doc:
        pix = doc[0].get_pixmap(matrix=fitz.Matrix(1.5, 1.5))
        img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)

    img = img.filter(ImageFilter.GaussianBlur(radius=1))
    img = ImageEnhance.Contrast(img).enhance(0.85)
    img = img.rotate(rng.randint(-3, 3), fillcolor=(255, 255, 255))
    img.save(img_path)


# ==========================================
# BLOCK 4: Malformed Files
# ==========================================
def write_corrupt_pdf(path: Path):
    path.write_bytes(b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog\n broken bytes")


def write_locked_pdf(path: Path):
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=12)
    pdf.cell(0, 10, "TAX INVOICE: INV-0000", ln=True)
    pdf.output(str(path))
    with fitz.open(str(path)) as doc:
        doc.save(
            str(path) + ".tmp",
            encryption=fitz.PDF_ENCRYPT_AES_256,
            owner_pw="owner123",
            user_pw="secret123",
        )
    Path(str(path) + ".tmp").replace(path)


def write_blank_pdf(path: Path):
    pdf = FPDF()
    pdf.add_page()
    pdf.output(str(path))


def write_notes_txt(path: Path):
    path.write_text(
        "Scanned invoice notes - not an invoice file.\n"
        "Uploading this must be rejected because .txt is not an accepted format.\n",
        encoding="utf-8",
    )


# ==========================================
# BLOCK 5: Manifest Records
# ==========================================
def expected_extraction(data: dict) -> dict:
    return {
        "invoice_no": data["invoice_no"],
        "date": data["date"],
        "vendor_name": clip(data["vendor_name"], 40),
        "gstin": data["gstin"],
        "taxable_value": round(data["taxable_value"], 2),
        "cgst": round(data["cgst"], 2),
        "sgst": round(data["sgst"], 2),
        "igst": round(data["igst"], 2),
        "total": round(data["total"], 2),
    }


def expected_financial_year(date_str: str) -> str:
    try:
        _, month, year = (int(part) for part in date_str.split("-"))
    except ValueError:
        return "UNKNOWN"
    start = year if month >= 4 else year - 1
    return f"{start}-{str(start + 1)[-2:]}"


class Dataset:
    """Writes files and collects one manifest entry per file."""

    def __init__(self):
        self.records = []
        self.counter = 0

    def _paths(self, client: str, category: str, suffix: str):
        self.counter += 1
        name = f"invoice_{self.counter:03d}{suffix}"
        file_path = DATASET_DIR / client / category / name
        file_path.parent.mkdir(parents=True, exist_ok=True)
        txt_path = TEXT_DIR / client / category / f"{Path(name).stem}.txt"
        return file_path, txt_path

    def _record(self, file_path: Path, client: str, category: str, scenario: str,
                file_type: str, extraction_path, text_file, extraction, year, validation, note):
        self.records.append({
            "file": file_path.relative_to(BASE_DIR).as_posix(),
            "client": client,
            "category": category,
            "scenario": scenario,
            "file_type": file_type,
            "extraction_path": extraction_path,
            "text_file": text_file.relative_to(BASE_DIR).as_posix() if text_file else None,
            "expected_extraction": extraction,
            "expected_financial_year": year,
            "expected_validation": validation,
            "note": note,
        })

    def add_invoice(self, client: str, category: str, data: dict,
                    layout: str = "standard", scan: bool = False):
        suffix = ".jpg" if scan else ".pdf"
        file_path, txt_path = self._paths(client, category, suffix)

        if layout == "alt":
            lines = alt_layout_lines(data)
        elif layout == "missing_gstin":
            lines = missing_gstin_lines(data)
        else:
            lines = standard_lines(data)

        if scan:
            temp_pdf = file_path.with_name(file_path.stem + "_source.pdf")
            write_pdf(lines, temp_pdf)
            write_text_dump(temp_pdf, txt_path)
            create_scan(temp_pdf, file_path)
            temp_pdf.unlink()
        else:
            write_pdf(lines, file_path)
            write_text_dump(file_path, txt_path)

        is_valid = not data["rules"]
        self._record(
            file_path, client, category, data["scenario"],
            "jpg" if scan else "pdf", "ocr" if scan else "pdf_text", txt_path,
            expected_extraction(data), expected_financial_year(data["date"]),
            {
                "is_valid": is_valid,
                "status": "Valid" if is_valid else "Needs Review",
                "rules": data["rules"],
            },
            data["note"],
        )

    def add_blank_pdf(self, client: str, category: str):
        file_path, txt_path = self._paths(client, category, ".pdf")
        write_blank_pdf(file_path)
        write_text_dump(file_path, txt_path)
        self._record(
            file_path, client, category, "no_text_pdf", "pdf", "pdf_text", txt_path,
            None, "UNKNOWN",
            {
                "is_valid": False, "status": "Needs Review",
                "rules": ["extraction_incomplete", "gstin_format"],
            },
            "Empty page: every field parses as UNKNOWN, so both checks fail.",
        )

    def add_raw(self, client: str, name: str, writer):
        file_path = DATASET_DIR / client / MALFORMED_CATEGORY / name
        file_path.parent.mkdir(parents=True, exist_ok=True)
        writer(file_path)
        self._record(
            file_path, client, MALFORMED_CATEGORY, Path(name).stem,
            file_path.suffix.lstrip("."), None, None, None, None,
            {"is_valid": False, "status": "failed", "rules": []},
            "Expected to be rejected at upload or marked failed while processing.",
        )


# ==========================================
# BLOCK 6: Main Plan
# ==========================================
def add_valid_set(ds: Dataset, client: str) -> list:
    """30 valid invoices: 22 text PDFs and 8 noisy scans."""
    pool = []
    for _ in range(30):
        scenario = "valid_intra" if rng.random() < 0.5 else "valid_inter"
        data = build_invoice(scenario)
        data["is_scan"] = len(pool) % 4 == 0 or len(pool) == 30
        pool.append(data)
        ds.add_invoice(client, VALID_CATEGORY, data, scan=data["is_scan"])
    return pool


def add_invalid_set(ds: Dataset, client: str, valid_pool: list):
    """35 files, each failing the rules listed in the manifest."""
    for _ in range(8):
        ds.add_invoice(client, INVALID_CATEGORY, build_invoice("invalid_gstin"))
    for _ in range(5):
        ds.add_invoice(client, INVALID_CATEGORY, build_invoice("tax_split_both"))
    for _ in range(5):
        ds.add_invoice(client, INVALID_CATEGORY, build_invoice("cgst_sgst_mismatch"))
    for _ in range(8):
        ds.add_invoice(client, INVALID_CATEGORY, build_invoice("math_error"))
    for _ in range(5):
        ds.add_invoice(client, INVALID_CATEGORY, build_invoice("multiple_errors"))

    # Duplicates reuse the number and date of an earlier text invoice of the same client.
    text_pool = [data for data in valid_pool if not data.get("is_scan")]
    for _ in range(4):
        base = rng.choice(text_pool)
        clone = build_invoice("duplicate")
        clone["invoice_no"] = base["invoice_no"]
        clone["date"] = base["date"]
        clone["rules"] = ["duplicate"]
        clone["note"] = (
            f"Same number and date as {base['invoice_no']} ({base['date']}) "
            "for this client."
        )
        ds.add_invoice(client, INVALID_CATEGORY, clone)


def add_edge_set(ds: Dataset, client: str, other_client_pool: list):
    """10 files: financial years, big amounts, other layouts, empty PDF."""
    ds.add_invoice(client, EDGE_CATEGORY, build_invoice("fy_boundary_march"))
    ds.add_invoice(client, EDGE_CATEGORY, build_invoice("fy_boundary_april"))
    ds.add_invoice(client, EDGE_CATEGORY, build_invoice("large_amount"))
    ds.add_invoice(client, EDGE_CATEGORY, build_invoice("large_amount"))
    ds.add_invoice(client, EDGE_CATEGORY, build_invoice("exempt"))
    ds.add_invoice(client, EDGE_CATEGORY, build_invoice("missing_gstin"), layout="missing_gstin")

    # A different but supported layout: supplier/invoice labels and tax names.
    for _ in range(2):
        data = build_invoice("alt_layout")
        data["rules"] = []
        data["note"] = (
            "Second supported layout: reads Supplier Name, Invoice Serial No., "
            "Amount Before Tax, Central/State/Integrated Tax and Net Amount Payable."
        )
        ds.add_invoice(client, EDGE_CATEGORY, data, layout="alt")

    # Same number and date as another client's invoice: must NOT be a duplicate.
    base = rng.choice([data for data in other_client_pool if not data.get("is_scan")])
    clone = build_invoice("cross_client_same_number")
    clone["invoice_no"] = base["invoice_no"]
    clone["date"] = base["date"]
    clone["note"] = (
        f"Reuses {base['invoice_no']} dated {base['date']} from another client. "
        "Client isolation means this is not a duplicate."
    )
    ds.add_invoice(client, EDGE_CATEGORY, clone)

    ds.add_blank_pdf(client, EDGE_CATEGORY)


def main():
    for folder in (DATASET_DIR, TEXT_DIR):
        if folder.exists():
            shutil.rmtree(folder)
    if MANIFEST_PATH.exists():
        MANIFEST_PATH.unlink()

    ds = Dataset()

    # Valid invoices first, so duplicates and cross-client cases can copy from them.
    valid_pools = {client: add_valid_set(ds, client) for client in CLIENTS}

    for client in CLIENTS:
        add_invalid_set(ds, client, valid_pools[client])

    for index, client in enumerate(CLIENTS):
        other = CLIENTS[(index + 1) % len(CLIENTS)]
        add_edge_set(ds, client, valid_pools[other])

    for client in CLIENTS:
        ds.add_raw(client, "corrupt_invoice.pdf", write_corrupt_pdf)
        ds.add_raw(client, "locked_invoice.pdf", write_locked_pdf)
        ds.add_raw(client, "invoice_notes.txt", write_notes_txt)

    manifest = {
        "seed": SEED,
        "clients": CLIENTS,
        "categories": {
            VALID_CATEGORY: "Passes every validation rule.",
            INVALID_CATEGORY: "Fails exactly the rules listed under expected_validation.",
            EDGE_CATEGORY: "Financial year boundaries, big amounts, other layouts, empty PDF.",
            MALFORMED_CATEGORY: "Rejected at upload or marked failed while processing.",
        },
        "rule_names": {
            "gstin_format": "GSTIN length or checksum is wrong.",
            "tax_split": "IGST and CGST/SGST appear together.",
            "cgst_sgst_mismatch": "CGST and SGST differ by more than 5 paise.",
            "math_total": "Total is not taxable value plus taxes.",
            "duplicate": "Same invoice number and date for the same client.",
            "extraction_incomplete": "No taxable value or tax could be read.",
        },
        "file_count": len(ds.records),
        "files": ds.records,
    }
    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    invoices = sum(1 for r in ds.records if r["expected_extraction"])
    print(f"Wrote {len(ds.records)} files ({invoices} invoices) to {DATASET_DIR}")
    print(f"Manifest: {MANIFEST_PATH}")


if __name__ == "__main__":
    main()
