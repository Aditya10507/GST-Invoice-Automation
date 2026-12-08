# Submission checklist

The portal asks for one zip with the code and a short demo video on Google Drive.
This file is the checklist for both.

## What goes in the zip

Include:

- `Backend/` (code only)
- `Frontend/` (templates and `assets/tailwind.js`)
- `Datasets/` (synthetic invoices and `expected.json`)
- `Dockerfile`, `docker-compose.yml`, `requirements.txt`
- `README.MD`, `SUBMISSION.md`

Do **not** include:

- `Backend/gst_inbox.db` or any other `*.db`
- `Backend/uploads/` or `Backend/watched_folder/` contents
- `Backend/__pycache__/`, `.venv/`, `venv/`, `dist/`, `build/`
- any `*.zip` or backup folder

A ready-to-upload zip is built as `GST-Invoice-Inbox-submission.zip` in the project
root. It already follows this list.

## Clean install (Windows)

```powershell
python -m venv venv
venv\Scripts\Activate.ps1
pip install -r requirements.txt
$env:SESSION_SECRET="replace-with-a-long-random-string"
$env:ADMIN_PASSWORD="replace-the-default-password"
python -m uvicorn main:app --app-dir Backend --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000 and log in as `admin` with the password you set.

The first start creates the database, the admin account and `Default CA Client`.
The app is localhost-only.

## Demo video (5–7 minutes)

1. **Start and log in.** Show the clean install command and the login page.
2. **Add a client.** Clients → add `Sharma Traders`.
3. **Bulk upload valid invoices.** Dashboard → select the client → upload several
   files from `Datasets/synthetic_invoices/Sharma Traders/valid/`. Show the Valid count.
4. **Upload invalid invoices.** Upload a few from `invalid/`. Open the Needs Review
   list and show the explained rules (checksum, tax split, totals, duplicate).
5. **Review one invoice.** Open a doubtful invoice, show the document beside the
   editable fields, correct a field, save, and show it becoming Valid.
6. **Approve and export.** Approve a valid invoice, then download CSV, Tally XML and
   the monthly purchase register.
7. **Audit log.** Show the field-level history of the edit you just made.
8. **Watched folder.** Drop one PDF into
   `Backend/watched_folder/Sharma Traders/` and show it move to `processed/`.
9. **Health check.** Open http://127.0.0.1:8000/health and show the JSON status.

Keep the video short; the reviewer mainly needs to see install, upload, review,
approve, export and audit.

## Accuracy (from the bundled evaluator)

```powershell
python Datasets/evaluate.py          # text PDFs
python Datasets/evaluate.py --ocr    # text PDFs and scans
```

- Text PDFs: every field 100% except a missing GSTIN, which is reported as `UNKNOWN`
  instead of an empty string; validation 100%.
- Scans: GSTIN about 92%, validation about 91%. OCR misses are routed to the review
  queue instead of being silently accepted.

## Known limits (say this honestly)

- The rule-based parser supports the two layouts in `Datasets/`. For unknown layouts,
  enable the optional LLM path (`LLM_EXTRACTION=1`) or correct the fields in review.
- OCR is LiteParse/OCRia-nano, not Tesseract; it installs as a Python wheel with no
  system binary.
- Uploads are processed synchronously; a large scan batch waits for OCR.
- The Tally XML is a minimal import envelope; confirm ledger names in Tally.
- Client delete and staff password reset are not included (not in the brief).
