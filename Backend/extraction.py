# Backend/extraction.py
# Turns an uploaded file into a validated InvoiceData object. Text PDFs are
# read directly; scanned PDFs and images go through LiteParse OCR.

import json
import os
import re
import urllib.request
from pathlib import Path

import fitz
from pydantic import BaseModel, ConfigDict, Field, field_validator

from OCR_engine import extract_text
from Validation_engine import normalize_gstin


# ==========================================
# BLOCK 1: Strict output schema
# ==========================================
class LineItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: str = ""
    quantity: float = 0.0
    rate: float = 0.0

    @property
    def amount(self) -> float:
        return round(self.quantity * self.rate, 2)


class InvoiceData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    invoice_no: str = "UNKNOWN"
    date: str = "UNKNOWN"
    vendor_name: str = "UNKNOWN"
    gstin: str = "UNKNOWN"
    place_of_supply: str = ""
    taxable_value: float = 0.0
    cgst: float = 0.0
    sgst: float = 0.0
    igst: float = 0.0
    total: float = 0.0
    line_items: list[LineItem] = Field(default_factory=list)

    @field_validator("gstin")
    @classmethod
    def fix_gstin(cls, value: str) -> str:
        value = (value or "").strip().upper()
        return normalize_gstin(value) if value else "UNKNOWN"

    @field_validator("place_of_supply")
    @classmethod
    def fix_state_code(cls, value: str) -> str:
        digits = re.sub(r"\D", "", value or "")
        return digits.zfill(2) if 1 <= len(digits) <= 2 else ""


# ==========================================
# BLOCK 2: Small parsing helpers
# ==========================================
def clean_number(text: str) -> float:
    """Reads '12,000.00' and common OCR digit swaps; bad input becomes 0."""
    if not text:
        return 0.0
    text = text.replace("O", "0").replace("I", "1")
    text = re.sub(r"[^0-9.,-]", "", text).replace(",", "")
    try:
        return float(text)
    except ValueError:
        return 0.0


def parse_line_items(text: str) -> list[LineItem]:
    """Reads simple 'description | qty | rate' rows and ignores headers."""
    items = []
    for line in (text or "").splitlines():
        parts = [part.strip() for part in line.split("|")]
        if len(parts) != 3 or not re.fullmatch(r"\d+(?:\.\d+)?", parts[1]):
            continue
        quantity, rate = float(parts[1]), clean_number(parts[2])
        if quantity > 0 and rate > 0:
            items.append(LineItem(description=parts[0][:120], quantity=quantity, rate=rate))
    return items


def _match(pattern: str, text: str, group: int = 1, flags: int = 0) -> str:
    found = re.search(pattern, text, flags)
    return found.group(group) if found else ""


# ==========================================
# BLOCK 3: Document -> text -> InvoiceData
# ==========================================
def read_document(path: Path) -> str:
    """All-page PDF text, with OCR fallback for scans and empty PDFs."""
    if path.suffix.lower() != ".pdf":
        return extract_text(str(path))

    with fitz.open(str(path)) as document:
        if document.needs_pass:
            raise ValueError("PDF is password-protected; upload an unlocked file.")
        if document.page_count == 0:
            raise ValueError("PDF is corrupt or has no pages.")
        page_text = [page.get_text().strip() for page in document]
    text = "\n".join(part for part in page_text if part).strip()
    # No text layer at all means the PDF is a scan; let LiteParse read it.
    return text if text else extract_text(str(path))


def parse_invoice(text: str) -> InvoiceData:
    """Extracts header fields from the two supported layouts, then validates types."""
    raw_text = text or ""
    text = raw_text.upper().replace("INV.", "INV-").replace("IGST:O", "IGST:0")
    line_items = parse_line_items(text)
    taxable_value = clean_number(_match(
        r"(?:TAXABLE\s+VALUE|AMOUNT\s+BEFORE\s+TAX)[:\s]+([\d,]+(?:\.\d+)?)", text))
    if taxable_value == 0 and line_items:       # OCR missed the amount label
        taxable_value = round(sum(item.amount for item in line_items), 2)

    gstin = _match(r"GSTIN[:\s]+([A-Z0-9]{15})", text)
    if not gstin:                               # OCR garbled the "GSTIN" label
        gstin = _match(r"\b(\d{2}[A-Z]{5}\d{4}[A-Z][A-Z0-9]Z[A-Z0-9])\b", text)
    invoice_no = _match(r"INVOICE[:\s]+INV[-.]\s*([A-Z0-9][A-Z0-9/-]*)", text)
    if not invoice_no:
        invoice_no = _match(
            r"(?:INVOICE\s+SERIAL\s+NO\.?|INVOICE\s+NO\.?)[:\s]+([A-Z0-9][A-Z0-9/-]*)", text)
    if not invoice_no:
        invoice_no = _match(
            r"INVOICE[:\s]+(?:INV[-.\s]*)?(?!DATE\b|INVOICE\b)([A-Z0-9][A-Z0-9/-]*)", text)
    invoice_no = re.sub(r"^INV[-.\s]*", "", invoice_no, flags=re.IGNORECASE)
    vendor_name = _match(r"(?:VENDOR|SUPPLIER\s+NAME)[:\s]+(.+)", raw_text, flags=re.IGNORECASE)
    vendor_name = re.sub(r"\s+", " ", vendor_name).strip() if vendor_name else "UNKNOWN"

    return InvoiceData(
        invoice_no=f"INV-{invoice_no}" if invoice_no else "UNKNOWN",
        date=(_match(r"(?:INVOICE\s+)?DATE[:\s]+(\d{2}[-/]\d{2}[-/]\d{4})", text) or "UNKNOWN").replace("/", "-"),
        vendor_name=vendor_name,
        gstin=gstin or "UNKNOWN",
        place_of_supply=_match(r"(?:PLACE\s+OF\s+SUPPLY|POS)[:\s]+(\d{1,2})", text),
        taxable_value=taxable_value,
        cgst=clean_number(_match(r"\b(?:CGST|CENTRAL\s+TAX)\b[:\s]+([\d,]+(?:\.\d+)?)", text)),
        sgst=clean_number(_match(r"\b(?:SGST|STATE\s+TAX)\b[:\s]+([\d,]+(?:\.\d+)?)", text)),
        igst=clean_number(_match(r"\b(?:IGST|INTEGRATED\s+TAX)\b[:\s]+([\d,]+(?:\.\d+)?)", text)),
        total=clean_number(_match(r"\b(?:TOTAL|NET\s+AMOUNT\s+PAYABLE)\b[:\s]+([\d,]+(?:\.\d+)?)", text)),
        line_items=line_items,
    )


# ==========================================
# BLOCK 4: Optional LLM extraction
# ==========================================
LLM_FIELDS = tuple(InvoiceData.model_fields)


def _llm_enabled() -> bool:
    return os.environ.get("LLM_EXTRACTION", "").strip().lower() in {"1", "true", "yes"}


def _llm_json(content: str) -> dict:
    content = content.strip()
    if content.startswith("```"):
        content = re.sub(r"^```(?:json)?\s*", "", content)
        content = re.sub(r"\s*```$", "", content)
    return json.loads(content)


def llm_parse_invoice(text: str) -> InvoiceData | None:
    """Optional OpenAI-compatible extraction. Returns None when disabled or on error."""
    api_key = os.environ.get("LLM_API_KEY", "").strip()
    if not _llm_enabled() or not api_key or not text.strip():
        return None

    base_url = os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    model = os.environ.get("LLM_MODEL", "gpt-4o-mini").strip()
    prompt = (
        "Extract the purchase-invoice fields from the text below. Return ONLY a JSON "
        "object with these keys: invoice_no, date, vendor_name, gstin, place_of_supply, "
        "taxable_value, cgst, sgst, igst, total, line_items. date must be DD-MM-YYYY. "
        "line_items must be an array of objects with description, quantity and rate. "
        "Use 0 for missing amounts and an empty string for missing text. Do not add "
        "extra keys or commentary.\n\nINVOICE TEXT:\n" + text[:12000]
    )
    body = json.dumps({
        "model": model,
        "temperature": 0,
        "messages": [{"role": "user", "content": prompt}],
    }).encode("utf-8")
    request = urllib.request.Request(
        f"{base_url}/chat/completions",
        data=body,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = json.loads(response.read().decode("utf-8"))
        parsed = _llm_json(payload["choices"][0]["message"]["content"])
        if not isinstance(parsed, dict):
            return None
        return InvoiceData.model_validate({key: parsed[key] for key in LLM_FIELDS if key in parsed})
    except Exception as exc:
        print(f"LLM extraction unavailable ({exc}); using the rule-based parser.")
        return None


def extract_invoice(path: Path) -> InvoiceData:
    """The one function the processing pipeline needs."""
    text = read_document(path)
    llm_result = llm_parse_invoice(text)
    return llm_result if llm_result is not None else parse_invoice(text)
