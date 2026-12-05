# GST Invoice Automation Inbox

A lightweight, local, and secure invoice processing pipeline built specifically for Chartered Accountant (CA) firms and small offices. It automates the extraction, validation, and accounting export of GST purchase invoices, saving days of manual data entry every month.

## 🌟 Key Features

* **Multi-Client Workspace:** Completely isolated workspaces for different clients. Invoices and financial years are tracked separately to prevent data cross-contamination.
* **Local OCR (Zero Cloud APIs):** Uses **LiteParse with OCRia-nano-1** to read scanned images directly on your CPU. No cloud subscriptions, no data privacy risks, and it works offline.
* **Intelligent Validation Engine:** Automatically flags bad GSTINs, math errors (Taxable + Taxes ≠ Total), and duplicate invoice numbers within the same financial year.
* **Side-by-Side Review Queue:** Staff can view the original zoomed-in document next to the extracted data, with live arithmetic feedback to quickly correct OCR errors.
* **Drop-and-Forget Watched Folder:** A background worker continuously monitors a local folder. Just drop PDFs into a client's folder, and the system processes them automatically.
* **Secure Audit Logging:** Every edit made by a staff member is tracked (who changed what field, from old value to new value) with a secure session-based login.
* **One-Click Exports:** Export approved, clean invoices directly to **Tally (XML)**, **CSV**, or a **Monthly Purchase Register** report.

---

## 🚀 Quick Start (Easy Install via Docker)

This application is fully containerized to run on any machine (Windows, Mac, Linux) without needing to install Python or manage dependencies.

### Prerequisites
1. Download and install [Docker Desktop](https://www.docker.com/products/docker-desktop/).
2. Ensure Docker Desktop is running.

### Installation & Run
Open your terminal (or PowerShell) in the project root directory and run:

```bash
# 1. Build the application image (this may take a few minutes on first run)
docker-compose build

# 2. Start the application
docker-compose up