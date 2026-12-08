# GST Invoice Automation Inbox

A local-first GST purchase-invoice inbox for CA firms. Staff upload or drop invoices,
the app extracts and validates the fields, doubtful invoices go to a review queue, and
approved invoices export to CSV, Tally XML or a monthly purchase register.

Everything runs locally: SQLite for storage and LiteParse/OCRia-nano-1 for OCR. No cloud
API is required.

## Features

- Multi-client workspace with a financial-year filter and an invoice inbox per client.
- Single or bulk upload of PDFs, JPGs and PNGs, plus a polled watched folder.
- Text PDFs are read directly; scanned PDFs and images go through local OCR.
- Strict extraction schema with line items, place of supply and financial year.
- Optional OpenAI-compatible LLM extraction for unfamiliar layouts, with the
  rule-based parser as an offline fallback.
- Offline UI assets: Tailwind is vendored, so the app does not need a CDN.
- Validation: GSTIN checksum, date, state vs place of supply, CGST/SGST vs IGST,
  CGST = SGST, totals, line totals, rounding and duplicates per client/year.
- Review screen: document beside editable fields, every failed rule explained.
- Explicit approval before export; only valid + approved invoices are exported.
- CSV, Tally-compatible XML voucher and monthly purchase-register exports.
- Per-staff login, admin-only staff creation and a field-level audit log.
- Processing status, failed-file list and a `/health` endpoint.

## Quick start (Docker)

```bash
docker-compose build
docker-compose up
```

Open http://localhost:8000 and log in with `admin` / `admin123` (or the values you set
below). Data is stored in `./data` (database, uploads and watched folders).

The compose file binds the port to `127.0.0.1`, so only this computer can reach the app.

Set these before first run:

```bash
SESSION_SECRET=replace-with-a-long-random-string
ADMIN_PASSWORD=replace-the-default-password
```

On Linux/macOS:

```bash
SESSION_SECRET=... ADMIN_PASSWORD=... docker-compose up
```

On Windows PowerShell:

```powershell
$env:SESSION_SECRET="replace-with-a-long-random-string"
$env:ADMIN_PASSWORD="replace-the-default-password"
docker-compose up
```

## Local development

Requires Python 3.11.

```powershell
python -m venv venv
venv\Scripts\Activate.ps1
pip install -r requirements.txt
$env:SESSION_SECRET="replace-with-a-long-random-string"
$env:ADMIN_PASSWORD="replace-the-default-password"
python -m uvicorn main:app --app-dir Backend --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000 and log in as `admin` with the password you set.
`--host 127.0.0.1` keeps the server on localhost only.

The app uses `Backend/` as its data folder by default. Set `DATA_DIR` to store the
database, uploads and watched folders somewhere else. On first start the app creates
the database, the admin account and a `Default CA Client`. `ADMIN_PASSWORD` is used only
when no staff account exists; without it the password is `admin123`.

The OCR engine is LiteParse/OCRia-nano, installed as a normal Python wheel. Unlike
Tesseract it does not need a separate system binary, so the same `pip install` works on
a clean computer.

## Optional LLM extraction

The rule-based parser works fully offline and is the default. For layouts it does not
recognise, you can enable an OpenAI-compatible chat model:

```powershell
$env:LLM_EXTRACTION="1"
$env:LLM_API_KEY="your-api-key"
$env:LLM_MODEL="gpt-4o-mini"
# $env:LLM_BASE_URL="http://localhost:11434/v1"   # for a local OpenAI-compatible server
```

The model must return JSON, which is validated by the same strict schema. Any network
or validation error falls back to the rule-based parser, so uploads never fail because
the model is unavailable. Leave `LLM_EXTRACTION` unset to stay fully offline.

## How it works

1. **Upload** a PDF/image on the dashboard, or drop it into
   `<data folder>/watched_folder/<client name>/`. The watcher checks every 5 seconds.
2. **Extract**: text PDFs are parsed directly; image-only PDFs and images use OCR.
   The optional LLM path is tried first when enabled, otherwise the rule-based parser
   reads the two supported layouts.
3. **Validate** and store the invoice as `Valid` or `Needs Review`.
4. **Review** doubtful invoices side by side with the document, correct fields and save.
5. **Approve** valid invoices (clean invoices are approved automatically when first read).
6. **Export** approved invoices from the dashboard.

## Validation rules

- GSTIN is 15 characters with a valid checksum (common OCR swaps are repaired).
- Invoice number and vendor name must be readable.
- Date is a real `DD-MM-YYYY` date.
- Supplier GSTIN state code matches the place of supply for intra-state invoices.
- An invoice has either IGST or CGST/SGST, never both.
- CGST and SGST are equal (5-paise tolerance).
- Taxable value + taxes = total, and line quantity x rate = taxable value.
- The same invoice number/date cannot appear twice for one client in one financial year.

## Exports

| Format | Contents |
|---|---|
| CSV | Invoice number, date, vendor, GSTIN, place of supply, taxable value, taxes, total |
| Tally XML | Purchase vouchers with party, purchase and tax ledgers |
| Register | Monthly invoice count, taxable value, tax and total |

Only invoices with status `Valid` and `approved = true` are exported.

## Watched folder

```
<data folder>/watched_folder/<client name>/
  invoice.pdf          <- drop files here
  processed/           <- successfully processed files move here
  failed/              <- files that could not be processed move here
```

In local development the data folder is `Backend/`; in Docker it is `./data`.

## Tests and dataset

Run the unit tests:

```bash
python -m unittest discover -s Backend -p "test_*.py"
```

Measure extraction/validation accuracy against the bundled ground truth:

```bash
python Datasets/evaluate.py          # text PDFs
python Datasets/evaluate.py --ocr    # text PDFs and scans
```

`Datasets/expected.json` describes 156 files (150 invoices and 6 malformed) for two
clients. See
`Datasets/README.md` for upload order and scenario details.

## Project layout

```
Backend/
  main.py              routes, auth, upload/watcher, processing
  extraction.py        document text, rule-based parser, optional LLM, strict schema
  Validation_engine.py GST and arithmetic rules
  OCR_engine.py        LiteParse wrapper
  exports.py           CSV / Tally / register builders
  database.py          SQLAlchemy models and SQLite migration
  config.py            paths and data folder
Frontend/              Jinja templates
Frontend/assets/       vendored Tailwind build (works offline)
Datasets/              synthetic invoices and expected.json
SUBMISSION.md          zip and demo-video checklist
```

## Notes

- The rule-based parser understands the two layouts in the bundled dataset. For other
  layouts, enable the optional LLM path or correct the fields in the review screen.
- OCR uses LiteParse/OCRia-nano rather than Tesseract because it installs as a Python
  wheel and needs no system binary, which keeps the clean-computer install simple.
- Uploads are processed synchronously. Large batches wait for OCR to finish.
- The Tally XML is a minimal import envelope; confirm ledger names in Tally before use.
- The app binds to localhost by default; it is not exposed to other machines.

See `SUBMISSION.md` for the final zip contents and the demo-video checklist.
