# Backend/Validation_engine.py

from database import Invoice


# ==========================================
# BLOCK 1: Format & Identity Checks (GSTIN)
# ==========================================
def validate_gstin_format(gstin: str) -> list[str]:
    """Checks if the GSTIN is 15 characters and has a valid mathematical checksum."""
    errors = []

    if not gstin or len(gstin) != 15:
        errors.append("GSTIN must be exactly 15 characters long.")
        return errors

    # Map characters to numbers (0-9 -> 0-9, A-Z -> 10-35)
    char_map = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    weights = [2, 1, 2, 1, 2, 1, 2, 1, 2, 1, 2, 1, 2, 1]

    total_sum = 0
    for i in range(14):
        char = gstin[i].upper()
        if char not in char_map:
            errors.append(f"Invalid character '{char}' in GSTIN.")
            return errors
        total_sum += char_map.index(char) * weights[i]

    expected_char = char_map[(36 - (total_sum % 36)) % 36]
    if gstin[14].upper() != expected_char:
        errors.append(f"Invalid GSTIN checksum. Expected '{expected_char}', got '{gstin[14]}'.")

    return errors


# ==========================================
# BLOCK 2: Tax Logic & Compliance
# ==========================================
def validate_tax_logic(cgst: float, sgst: float, igst: float) -> list[str]:
    """Checks if the tax split follows intra-state vs inter-state rules."""
    errors = []
    has_igst = igst > 0
    has_cgst_sgst = cgst > 0 or sgst > 0

    # An invoice cannot carry both IGST and CGST/SGST
    if has_igst and has_cgst_sgst:
        errors.append("Tax Error: Invoice cannot have both IGST and CGST/SGST.")

    # For an intra-state sale, CGST and SGST must be equal (5 paise tolerance)
    if has_cgst_sgst and abs(cgst - sgst) > 0.05:
        errors.append(f"Tax Error: CGST (₹{cgst}) and SGST (₹{sgst}) must be equal.")

    return errors


# ==========================================
# BLOCK 3: Arithmetic & Math Checks
# ==========================================
def validate_math(taxable_value: float, cgst: float, sgst: float, igst: float, total: float) -> list[str]:
    """Checks if the final total matches the sum of taxable value and taxes."""
    errors = []
    calculated_total = taxable_value + cgst + sgst + igst

    if abs(calculated_total - total) > 0.05:
        errors.append(f"Math Error: Total should be ₹{calculated_total:.2f}, but is ₹{total:.2f}.")

    return errors


# ==========================================
# BLOCK 4: Duplicate Detection (per client, per year)
# ==========================================
def validate_duplicates(invoice_no: str, date: str, client_id: int,
                        financial_year: str, db_session, exclude_id: int = None) -> list[str]:
    """
    Looks for the same invoice number and date, but only inside this client
    and this financial year. Two different clients may reuse the same number.
    exclude_id skips the invoice's own record when re-validating an edit.
    """
    errors = []

    query = db_session.query(Invoice).filter(
        Invoice.client_id == client_id,
        Invoice.financial_year == financial_year,
        Invoice.invoice_no == invoice_no,
        Invoice.date == date,
    )
    if exclude_id is not None:
        query = query.filter(Invoice.id != exclude_id)

    if query.first():
        errors.append(
            f"Duplicate Error: Invoice '{invoice_no}' dated '{date}' already exists "
            f"for this client in {financial_year}."
        )

    return errors


# ==========================================
# BLOCK 5: Actionable Error Reporting (Orchestrator)
# ==========================================
def run_full_validation(invoice_data: dict, client_id: int, financial_year: str,
                        db_session, exclude_id: int = None) -> dict:
    """Runs all validation blocks and returns a structured report."""
    all_errors = []

    all_errors.extend(validate_gstin_format(invoice_data.get("gstin", "")))

    all_errors.extend(validate_tax_logic(
        invoice_data.get("cgst", 0), invoice_data.get("sgst", 0), invoice_data.get("igst", 0)))

    all_errors.extend(validate_math(
        invoice_data.get("taxable_value", 0), invoice_data.get("cgst", 0),
        invoice_data.get("sgst", 0), invoice_data.get("igst", 0), invoice_data.get("total", 0)))

    all_errors.extend(validate_duplicates(
        invoice_data.get("invoice_no", ""), invoice_data.get("date", ""),
        client_id, financial_year, db_session, exclude_id))

    is_valid = len(all_errors) == 0
    return {
        "is_valid": is_valid,
        "status": "Valid" if is_valid else "Needs Review",
        "errors": all_errors,
    }