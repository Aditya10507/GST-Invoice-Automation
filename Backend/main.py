# Backend/main.py

import os
import re
import io
import csv
import json
import shutil
import time
import threading
from pathlib import Path
from datetime import datetime
from xml.sax.saxutils import escape
from typing import List, Optional

import fitz
from fastapi import FastAPI, File, UploadFile, Form, Request, Depends, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse, Response, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware
from sqlalchemy.orm import Session
from passlib.context import CryptContext

from database import SessionLocal, Client, Document, Invoice, AuditLog, Staff
from Validation_engine import run_full_validation, normalize_gstin
from OCR_engine import extract_text_from_image

# ==========================================
# BLOCK 1: Paths, App Setup & Security
# ==========================================
BASE_DIR = Path(__file__).resolve().parent
FRONTEND_DIR = BASE_DIR.parent / "Frontend"
UPLOAD_DIR = BASE_DIR / "uploads"
WATCHED_DIR = BASE_DIR / "watched_folder"

app = FastAPI()
# Secret key for session cookies. Set SESSION_SECRET in the environment for real use;
# the fallback below only keeps local development working.
SESSION_SECRET = os.environ.get("SESSION_SECRET", "dev-only-secret")
if SESSION_SECRET == "dev-only-secret":
    print("WARNING: SESSION_SECRET is not set, using the insecure development key.")
app.add_middleware(SessionMiddleware, secret_key=SESSION_SECRET)

templates = Jinja2Templates(directory=str(FRONTEND_DIR))
os.makedirs(UPLOAD_DIR, exist_ok=True)
os.makedirs(WATCHED_DIR, exist_ok=True)

ALLOWED_EXTENSIONS = {".pdf", ".jpg", ".jpeg", ".png"}
MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB per file
WATCHER_STATE = {"alive": False, "last_scan": None}

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def get_current_staff(request: Request) -> Optional[str]:
    return request.session.get("staff_username")

def require_login(request: Request):
    if not request.session.get("staff_username"):
        # The Location header tells the browser to actually redirect to /login
        raise HTTPException(status_code=303, headers={"Location": "/login"})

@app.on_event("startup")
def startup_event():
    db = SessionLocal()
    # Seed a default admin staff member if none exists
    if not db.query(Staff).first():
        hashed_pw = pwd_context.hash("admin123")
        db.add(Staff(username="admin", password_hash=hashed_pw, is_admin=True))
        db.commit()
    
    if not db.query(Client).first():
        db.add(Client(name="Default CA Client"))
        db.commit()
    
    for client in db.query(Client).all():
        os.makedirs(WATCHED_DIR / client.name, exist_ok=True)
    db.close()

    watcher_thread = threading.Thread(target=watch_folders, daemon=True)
    watcher_thread.start()
    print("Background Watcher started...")

# ==========================================
# BLOCK 2: Auth Routes (Login / Logout)
# ==========================================
@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    return templates.TemplateResponse("login.html", {"request": request, "error": None})

@app.post("/login")
def login_submit(request: Request, username: str = Form(...), password: str = Form(...), db: Session = Depends(get_db)):
    staff = db.query(Staff).filter(Staff.username == username).first()
    if staff and pwd_context.verify(password, staff.password_hash):
        request.session["staff_username"] = staff.username
        return RedirectResponse(url="/", status_code=303)
    return templates.TemplateResponse("login.html", {"request": request, "error": "Invalid username or password"})

@app.get("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse(url="/login", status_code=303)

# ==========================================
# BLOCK 3: Core Logic (Parser, FY, Processing)
# ==========================================
def clean_number(text: str) -> float:
    if not text: return 0.0
    text = text.replace(",", "").replace(" ", "").replace("O", "0").replace("I", "1")
    try: return float(text)
    except ValueError: return 0.0

def parse_text_to_dict(text: str) -> dict:
    text = text.upper().replace("INV.", "INV-").replace("IGST:O", "IGST:0")
    inv_no = re.search(r"INVOICE[:\s]+INV[-.\s]?(\d+)", text)
    date = re.search(r"DATE[:\s]+(\d{2}[-/]\d{2}[-/]\d{4})", text)
    vendor = re.search(r"VENDOR[:\s]+(.+)", text)
    gstin = re.search(r"GSTIN[:\s]+([A-Z0-9]{15})", text)
    taxable = re.search(r"TAXABLE\s+VALUE[:\s]+([\d,.\s]+)", text)
    cgst = re.search(r"CGST[:\s]+([\d,.\s]+)", text)
    sgst = re.search(r"SGST[:\s]+([\d,.\s]+)", text)
    igst = re.search(r"IGST[:\s]+([\d,.\s]+)", text)
    total = re.search(r"TOTAL[:\s]+([\d,.\s]+)", text)
    return {
        "invoice_no": f"INV-{inv_no.group(1)}" if inv_no else "UNKNOWN",
        "date": date.group(1) if date else "UNKNOWN",
        "vendor_name": vendor.group(1).strip() if vendor else "UNKNOWN",
        "gstin": normalize_gstin(gstin.group(1)) if gstin else "UNKNOWN",
        "taxable_value": clean_number(taxable.group(1)) if taxable else 0.0,
        "cgst": clean_number(cgst.group(1)) if cgst else 0.0,
        "sgst": clean_number(sgst.group(1)) if sgst else 0.0,
        "igst": clean_number(igst.group(1)) if igst else 0.0,
        "total": clean_number(total.group(1)) if total else 0.0,
    }

def get_financial_year(date_str: str) -> str:
    try:
        d = datetime.strptime(date_str, "%d-%m-%Y")
        start = d.year if d.month >= 4 else d.year - 1
        return f"{start}-{str(start + 1)[-2:]}"
    except ValueError: return "UNKNOWN"

def verify_client(client_id: int, db: Session) -> Client:
    client = db.query(Client).filter(Client.id == client_id).first()
    if not client: raise HTTPException(status_code=400, detail="Client does not exist.")
    return client

def get_client_invoice(invoice_id: int, client_id: int, db: Session) -> Invoice:
    """Loads an invoice, but only when it belongs to the requested client."""
    verify_client(client_id, db)
    inv = db.query(Invoice).filter(Invoice.id == invoice_id, Invoice.client_id == client_id).first()
    if not inv:
        raise HTTPException(status_code=404, detail="Invoice does not exist for this client.")
    return inv

def save_upload(file: UploadFile) -> Path:
    """Validates an upload and stores it under a name that never overwrites an existing file."""
    ext = Path(file.filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=400, detail=f"'{file.filename}': only PDF, JPG and PNG files are accepted.")

    contents = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(contents) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=400, detail=f"'{file.filename}' is larger than 10 MB.")

    dest = UPLOAD_DIR / Path(file.filename).name
    counter = 1
    while dest.exists():
        dest = UPLOAD_DIR / f"{Path(file.filename).stem}_{counter}{ext}"
        counter += 1

    with open(dest, "wb") as buffer:
        buffer.write(contents)
    return dest

def process_single_file(file_path: Path, client_id: int):
    db = SessionLocal()
    doc_id = None
    try:
        file_type = file_path.suffix.lower().lstrip('.')
        doc = Document(client_id=client_id, filename=file_path.name, file_type=file_type, status="pending")
        db.add(doc); db.commit(); db.refresh(doc)
        doc_id = doc.id

        if file_type in ["jpg", "jpeg", "png"]:
            raw_text = extract_text_from_image(str(file_path))
        else:
            with fitz.open(str(file_path)) as doc_pdf:
                raw_text = doc_pdf[0].get_text()

        data = parse_text_to_dict(raw_text)
        financial_year = get_financial_year(data["date"])
        report = run_full_validation(data, client_id, financial_year, db)

        inv = Invoice(
            document_id=doc.id, client_id=client_id, financial_year=financial_year,
            invoice_no=data["invoice_no"], date=data["date"], vendor_name=data["vendor_name"],
            gstin=data["gstin"], taxable_value=data["taxable_value"],
            cgst=data["cgst"], sgst=data["sgst"], igst=data["igst"], total=data["total"],
            validation_status=report["status"], validation_errors=json.dumps(report["errors"]),
        )
        doc.status = "processed"
        db.add(inv); db.commit()
        print(f"Processed: {file_path.name}")
    except Exception as e:
        db.rollback()
        print(f"Error processing {file_path.name}: {e}")
        # Keep the failure on the document row so it is visible in the UI, not only in the log.
        if doc_id is not None:
            failed_doc = db.query(Document).filter(Document.id == doc_id).first()
            if failed_doc:
                failed_doc.status = "failed"
                # Keep the message readable in the UI: no absolute server paths.
                failed_doc.error_message = str(e).replace(str(BASE_DIR), "")[:1000]
                db.commit()
    finally:
        db.close()

def watch_folders():
    while True:
        try:
            WATCHER_STATE["alive"] = True
            WATCHER_STATE["last_scan"] = datetime.utcnow().isoformat(timespec="seconds")
            db = SessionLocal()
            clients = {c.name.lower(): c.id for c in db.query(Client).all()}
            db.close()
            if not WATCHED_DIR.exists(): continue
            for client_folder in WATCHED_DIR.iterdir():
                if not client_folder.is_dir(): continue
                client_name_lower = client_folder.name.lower()
                if client_name_lower not in clients: continue
                client_id = clients[client_name_lower]
                processed_dir = client_folder / "processed"
                os.makedirs(processed_dir, exist_ok=True)
                for file_path in client_folder.iterdir():
                    if file_path.is_file() and file_path.suffix.lower() in ['.pdf', '.jpg', '.jpeg', '.png']:
                        process_single_file(file_path, client_id)
                        dest = processed_dir / file_path.name
                        counter = 1
                        while dest.exists():
                            dest = processed_dir / f"{file_path.stem}_{counter}{file_path.suffix}"
                            counter += 1
                        shutil.move(str(file_path), str(dest))
        except Exception as e:
            print(f"Watcher error: {e}")
        time.sleep(5)

@app.get("/health")
def health(db: Session = Depends(get_db)):
    """Readiness check for the database and the watched-folder worker."""
    try:
        client_count = db.query(Client).count()
        db_ok = True
    except Exception as e:
        client_count, db_ok = 0, False
        print(f"Health check: database unavailable: {e}")
    watcher_ok = WATCHER_STATE["alive"]
    return JSONResponse(
        status_code=200 if (db_ok and watcher_ok) else 503,
        content={
            "status": "ok" if (db_ok and watcher_ok) else "degraded",
            "database": {"ok": db_ok, "clients": client_count},
            "watcher": {"running": watcher_ok, "last_scan": WATCHER_STATE["last_scan"]},
        },
    )

# ==========================================
# BLOCK 4: Protected App Routes
# ==========================================
@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request, client_id: str = None, rejected: str = None, db: Session = Depends(get_db)):
    require_login(request)
    staff = get_current_staff(request)
    c_id = int(client_id) if client_id else None
    clients = db.query(Client).order_by(Client.name).all()
    client_names = {c.id: c.name for c in clients}
    query = db.query(Invoice)
    if c_id: query = query.filter(Invoice.client_id == c_id)
    invoices = query.order_by(Invoice.id.desc()).all()
    failed_query = db.query(Document).filter(Document.status == "failed")
    if c_id: failed_query = failed_query.filter(Document.client_id == c_id)
    failed_docs = failed_query.order_by(Document.id.desc()).limit(10).all()
    counts = {
        "total": len(invoices),
        "valid": sum(1 for i in invoices if i.validation_status == "Valid"),
        "review": sum(1 for i in invoices if i.validation_status != "Valid"),
    }
    return templates.TemplateResponse("index.html", {
        "request": request, "staff": staff, "invoices": invoices, "counts": counts,
        "clients": clients, "selected_client": c_id, "client_names": client_names,
        "failed_docs": failed_docs, "rejected": int(rejected) if rejected else 0,
    })

@app.get("/clients", response_class=HTMLResponse)
def clients_page(request: Request, db: Session = Depends(get_db)):
    require_login(request)
    staff = get_current_staff(request)
    clients = db.query(Client).order_by(Client.name).all()
    counts = {c.id: db.query(Invoice).filter(Invoice.client_id == c.id).count() for c in clients}
    return templates.TemplateResponse("clients.html", {"request": request, "staff": staff, "clients": clients, "counts": counts})

@app.post("/clients")
def add_client(request: Request, name: str = Form(...), db: Session = Depends(get_db)):
    require_login(request)
    name = name.strip()
    if name and not db.query(Client).filter(Client.name == name).first():
        db.add(Client(name=name)); db.commit()
        os.makedirs(WATCHED_DIR / name, exist_ok=True)
    return RedirectResponse(url="/clients", status_code=303)

@app.post("/upload")
def upload_file(request: Request, files: List[UploadFile] = File(...), client_id: int = Form(...), db: Session = Depends(get_db)):
    require_login(request)
    client = verify_client(client_id, db)
    rejected = []
    for file in files:
        try:
            process_single_file(save_upload(file), client.id)
        except HTTPException as e:
            rejected.append(e.detail)
            print(f"Rejected: {e.detail}")
    url = f"/?client_id={client.id}"
    if rejected: url += f"&rejected={len(rejected)}"
    return RedirectResponse(url=url, status_code=303)

@app.get("/review/{invoice_id}", response_class=HTMLResponse)
def review_page(invoice_id: int, request: Request, client_id: int, db: Session = Depends(get_db)):
    require_login(request)
    staff = get_current_staff(request)
    inv = get_client_invoice(invoice_id, client_id, db)
    doc = db.query(Document).filter(Document.id == inv.document_id).first()
    client = db.query(Client).filter(Client.id == inv.client_id).first()
    return templates.TemplateResponse("review.html", {
        "request": request, "staff": staff, "inv": inv, "doc": doc,
        "client_name": client.name if client else None,
        "errors": inv.error_list, "doc_url": f"/uploads/{doc.filename}",
    })

@app.post("/review/{invoice_id}")
def save_review(request: Request, invoice_id: int, client_id: int, invoice_no: str = Form(...), date: str = Form(...), 
                vendor_name: str = Form(...), gstin: str = Form(...), taxable_value: float = Form(...),
                cgst: float = Form(...), sgst: float = Form(...), igst: float = Form(...), total: float = Form(...),
                db: Session = Depends(get_db)):
    require_login(request)
    staff = get_current_staff(request)
    inv = get_client_invoice(invoice_id, client_id, db)
    new_values = {"invoice_no": invoice_no, "date": date, "vendor_name": vendor_name, "gstin": gstin.upper(),
                  "taxable_value": taxable_value, "cgst": cgst, "sgst": sgst, "igst": igst, "total": total}
    for field, new_value in new_values.items():
        old_value = getattr(inv, field)
        if str(old_value) != str(new_value):
            db.add(AuditLog(invoice_id=inv.id, field_name=field, old_value=str(old_value), new_value=str(new_value), changed_by=staff))
        setattr(inv, field, new_value)
    inv.financial_year = get_financial_year(inv.date)
    report = run_full_validation(new_values, inv.client_id, inv.financial_year, db, exclude_id=inv.id)
    inv.validation_status = report["status"]
    inv.validation_errors = json.dumps(report["errors"])
    db.commit()
    return RedirectResponse(url=f"/review/{invoice_id}?client_id={client_id}", status_code=303)

# ==========================================
# BLOCK 5: Audit Log Viewer
# ==========================================
@app.get("/audit", response_class=HTMLResponse)
def audit_logs(request: Request, client_id: str = None, db: Session = Depends(get_db)):
    require_login(request)
    staff = get_current_staff(request)
    c_id = int(client_id) if client_id else None
    account = db.query(Staff).filter(Staff.username == staff).first()
    is_admin = bool(account and account.is_admin)

    logs = db.query(AuditLog)
    if c_id:
        # Scope the log to invoices of one client only.
        client_invoice_ids = [row[0] for row in db.query(Invoice.id).filter(Invoice.client_id == c_id)]
        logs = logs.filter(AuditLog.invoice_id.in_(client_invoice_ids))
    elif not is_admin:
        # Staff without admin rights see only their own edits across clients.
        logs = logs.filter(AuditLog.changed_by == staff)
    logs = logs.order_by(AuditLog.changed_at.desc()).limit(100)

    # Enrich logs with invoice numbers for readability
    enriched_logs = []
    for log in logs.all():
        inv = db.query(Invoice).filter(Invoice.id == log.invoice_id).first()
        enriched_logs.append({
            "log": log,
            "invoice_no": inv.invoice_no if inv else "Unknown",
            "client_id": inv.client_id if inv else None
        })
    clients = db.query(Client).order_by(Client.name).all()
    return templates.TemplateResponse("audit.html", {
        "request": request, "staff": staff, "logs": enriched_logs,
        "clients": clients, "client_names": {c.id: c.name for c in clients}, "selected_client": c_id,
    })

# ==========================================
# BLOCK 6: Exports (CSV, Tally, Register)
# ==========================================
def get_valid_invoices(db: Session, client_id: int = None):
    query = db.query(Invoice).filter(Invoice.validation_status == "Valid")
    if client_id: query = query.filter(Invoice.client_id == client_id)
    return query.all()

def tally_date(date_str: str) -> str:
    try: return datetime.strptime(date_str, "%d-%m-%Y").strftime("%Y%m%d")
    except ValueError: return date_str

@app.get("/export/csv")
def export_csv(request: Request, client_id: str = None, db: Session = Depends(get_db)):
    require_login(request)
    c_id = int(client_id) if client_id else None
    invoices = get_valid_invoices(db, c_id)
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Invoice No", "Date", "Vendor", "GSTIN", "Taxable Value", "CGST", "SGST", "IGST", "Total"])
    for inv in invoices:
        writer.writerow([inv.invoice_no, inv.date, inv.vendor_name, inv.gstin, inv.taxable_value, inv.cgst, inv.sgst, inv.igst, inv.total])
    return Response(content=output.getvalue(), media_type="text/csv", headers={"Content-Disposition": "attachment; filename=approved_invoices.csv"})

@app.get("/export/tally")
def export_tally(request: Request, client_id: str = None, db: Session = Depends(get_db)):
    require_login(request)
    c_id = int(client_id) if client_id else None
    invoices = get_valid_invoices(db, c_id)
    messages = []
    for inv in invoices:
        ledgers = (f'<LEDGERENTRIES.LIST><LEDGERNAME>{escape(inv.vendor_name)}</LEDGERNAME><ISDEEMEDPOSITIVE>No</ISDEEMEDPOSITIVE><AMOUNT>{inv.total:.2f}</AMOUNT></LEDGERENTRIES.LIST>'
                   f'<LEDGERENTRIES.LIST><LEDGERNAME>Purchase</LEDGERNAME><ISDEEMEDPOSITIVE>Yes</ISDEEMEDPOSITIVE><AMOUNT>-{inv.taxable_value:.2f}</AMOUNT></LEDGERENTRIES.LIST>')
        if inv.cgst > 0: ledgers += f'<LEDGERENTRIES.LIST><LEDGERNAME>CGST</LEDGERNAME><ISDEEMEDPOSITIVE>Yes</ISDEEMEDPOSITIVE><AMOUNT>-{inv.cgst:.2f}</AMOUNT></LEDGERENTRIES.LIST>'
        if inv.sgst > 0: ledgers += f'<LEDGERENTRIES.LIST><LEDGERNAME>SGST</LEDGERNAME><ISDEEMEDPOSITIVE>Yes</ISDEEMEDPOSITIVE><AMOUNT>-{inv.sgst:.2f}</AMOUNT></LEDGERENTRIES.LIST>'
        if inv.igst > 0: ledgers += f'<LEDGERENTRIES.LIST><LEDGERNAME>IGST</LEDGERNAME><ISDEEMEDPOSITIVE>Yes</ISDEEMEDPOSITIVE><AMOUNT>-{inv.igst:.2f}</AMOUNT></LEDGERENTRIES.LIST>'
        messages.append(f'<MESSAGE><TALLYMESSAGE><VOUCHER VCHTYPE="Purchase" ACTION="Create"><DATE>{tally_date(inv.date)}</DATE><VOUCHERTYPENAME>Purchase</VOUCHERTYPENAME><VOUCHERNUMBER>{escape(inv.invoice_no)}</VOUCHERNUMBER><PARTYLEDGERNAME>{escape(inv.vendor_name)}</PARTYLEDGERNAME><PARTYGSTIN>{inv.gstin}</PARTYGSTIN>{ledgers}</VOUCHER></TALLYMESSAGE></MESSAGE>')
    xml = '<ENVELOPE><HEADER><TALLYREQUEST>Import Data</TALLYREQUEST></HEADER><BODY><IMPORTDATA><REQUESTDESC><REPORTNAME>Vouchers</REPORTNAME></REQUESTDESC><REQUESTDATA>' + "".join(messages) + '</REQUESTDATA></IMPORTDATA></BODY></ENVELOPE>'
    return Response(content=xml, media_type="application/xml", headers={"Content-Disposition": "attachment; filename=tally_vouchers.xml"})

@app.get("/export/register")
def export_register(request: Request, client_id: str = None, db: Session = Depends(get_db)):
    require_login(request)
    c_id = int(client_id) if client_id else None
    invoices = get_valid_invoices(db, c_id)
    monthly = {}
    for inv in invoices:
        try: month = datetime.strptime(inv.date, "%d-%m-%Y").strftime("%m-%Y")
        except ValueError: month = "Unknown"
        if month not in monthly: monthly[month] = {"count": 0, "taxable": 0.0, "cgst": 0.0, "sgst": 0.0, "igst": 0.0, "total": 0.0}
        monthly[month]["count"] += 1; monthly[month]["taxable"] += inv.taxable_value; monthly[month]["cgst"] += inv.cgst
        monthly[month]["sgst"] += inv.sgst; monthly[month]["igst"] += inv.igst; monthly[month]["total"] += inv.total
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Month", "Invoice Count", "Taxable Value", "CGST", "SGST", "IGST", "Total"])
    for month in sorted(monthly):
        m = monthly[month]
        writer.writerow([month, m["count"], round(m["taxable"], 2), round(m["cgst"], 2), round(m["sgst"], 2), round(m["igst"], 2), round(m["total"], 2)])
    return Response(content=output.getvalue(), media_type="text/csv", headers={"Content-Disposition": "attachment; filename=purchase_register.csv"})