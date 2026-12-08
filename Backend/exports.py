# Backend/exports.py
# Pure string builders: no database or request code, so they are easy to test.

import csv
import io
from datetime import datetime
from xml.sax.saxutils import escape


def _tally_date(date_str: str) -> str:
    try:
        return datetime.strptime(date_str, "%d-%m-%Y").strftime("%Y%m%d")
    except ValueError:
        return date_str


def build_csv(invoices) -> str:
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Invoice No", "Date", "Vendor", "GSTIN", "Place of Supply",
                     "Taxable Value", "CGST", "SGST", "IGST", "Total"])
    for inv in invoices:
        writer.writerow([inv.invoice_no, inv.date, inv.vendor_name, inv.gstin,
                         inv.place_of_supply, inv.taxable_value, inv.cgst,
                         inv.sgst, inv.igst, inv.total])
    return output.getvalue()


def build_register(invoices) -> str:
    """Monthly purchase register grouped by the invoice month."""
    monthly = {}
    for inv in invoices:
        try:
            month = datetime.strptime(inv.date, "%d-%m-%Y").strftime("%m-%Y")
        except ValueError:
            month = "Unknown"
        row = monthly.setdefault(month, {"count": 0, "taxable": 0.0, "cgst": 0.0,
                                         "sgst": 0.0, "igst": 0.0, "total": 0.0})
        row["count"] += 1
        row["taxable"] += inv.taxable_value
        row["cgst"] += inv.cgst
        row["sgst"] += inv.sgst
        row["igst"] += inv.igst
        row["total"] += inv.total

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Month", "Invoice Count", "Taxable Value", "CGST", "SGST", "IGST", "Total"])
    for month in sorted(monthly):
        row = monthly[month]
        writer.writerow([month, row["count"], round(row["taxable"], 2), round(row["cgst"], 2),
                         round(row["sgst"], 2), round(row["igst"], 2), round(row["total"], 2)])
    return output.getvalue()


def build_tally(invoices) -> str:
    """A minimal Tally purchase-voucher import envelope."""
    messages = []
    for inv in invoices:
        ledgers = (
            f'<LEDGERENTRIES.LIST><LEDGERNAME>{escape(inv.vendor_name)}</LEDGERNAME>'
            f'<ISDEEMEDPOSITIVE>No</ISDEEMEDPOSITIVE><AMOUNT>{inv.total:.2f}</AMOUNT></LEDGERENTRIES.LIST>'
            f'<LEDGERENTRIES.LIST><LEDGERNAME>Purchase</LEDGERNAME>'
            f'<ISDEEMEDPOSITIVE>Yes</ISDEEMEDPOSITIVE><AMOUNT>-{inv.taxable_value:.2f}</AMOUNT></LEDGERENTRIES.LIST>'
        )
        for name, amount in (("CGST", inv.cgst), ("SGST", inv.sgst), ("IGST", inv.igst)):
            if amount > 0:
                ledgers += (
                    f'<LEDGERENTRIES.LIST><LEDGERNAME>{name}</LEDGERNAME>'
                    f'<ISDEEMEDPOSITIVE>Yes</ISDEEMEDPOSITIVE><AMOUNT>-{amount:.2f}</AMOUNT></LEDGERENTRIES.LIST>'
                )
        place = f"<PLACEOFSUPPLY>{inv.place_of_supply}</PLACEOFSUPPLY>" if inv.place_of_supply else ""
        messages.append(
            f'<MESSAGE><TALLYMESSAGE><VOUCHER VCHTYPE="Purchase" ACTION="Create">'
            f'<DATE>{_tally_date(inv.date)}</DATE><VOUCHERTYPENAME>Purchase</VOUCHERTYPENAME>'
            f'<VOUCHERNUMBER>{escape(inv.invoice_no)}</VOUCHERNUMBER>'
            f'<PARTYLEDGERNAME>{escape(inv.vendor_name)}</PARTYLEDGERNAME>'
            f'<PARTYGSTIN>{inv.gstin}</PARTYGSTIN>{place}{ledgers}</VOUCHER></TALLYMESSAGE></MESSAGE>'
        )
    return (
        '<ENVELOPE><HEADER><TALLYREQUEST>Import Data</TALLYREQUEST></HEADER><BODY><IMPORTDATA>'
        '<REQUESTDESC><REPORTNAME>Vouchers</REPORTNAME></REQUESTDESC><REQUESTDATA>'
        + "".join(messages)
        + '</REQUESTDATA></IMPORTDATA></BODY></ENVELOPE>'
    )
