# Backend/main.py

import json
import os
import secrets
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from fastapi import FastAPI, File, UploadFile, Form, Request, Depends, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse, Response, JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware
from sqlalchemy.orm import Session
from passlib.context import CryptContext

from config import FRONTEND_DIR, UPLOAD_DIR, WATCHED_DIR
from database import SessionLocal, Client, Document, Invoice, AuditLog, Staff
from extraction import extract_invoice, parse_line_items
from exports import build_csv, build_register, build_tally
from Validation_engine import normalize_gstin, run_full_validation

# ==========================================
# BLOCK 1: App setup, constants, helpers
# ==========================================
app = FastAPI()
ASSETS_DIR = FRONTEND_DIR / "assets"
if ASSETS_DIR.is_dir():
    app.mount("/assets", StaticFiles(directory=str(ASSETS_DIR)), name="assets")

SESSION_SECRET = os.environ.get("SESSION_SECRET", "dev-only-secret")
if SESSION_SECRET == "dev-only-secret":
    print("WARNING: SESSION_SECRET is not set, using the insecure development key.")
app.add_middleware(SessionMiddleware, secret_key=SESSION_SECRET)

templates = Jinja2Templates(directory=str(FRONTEND_DIR))
ALLOWED_EXTENSIONS = {".pdf", ".jpg", ".jpeg", ".png"}
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
PER_PAGE = 50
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
        raise HTTPException(status_code=303, headers={"Location": "/login"})


def require_admin(request: Request, db: Session) -> Staff:
    require_login(request)
    staff = db.query(Staff).filter(Staff.username == get_current_staff(request)).first()
    if not staff or not staff.is_admin:
        raise HTTPException(status_code=403, detail="Admin access required.")
    return staff


def csrf_token(request: Request) -> str:
    token = request.session.get("csrf")
    if not token:
        token = secrets.token_urlsafe(16)
        request.session["csrf"] = token
    return token


def check_csrf(request: Request, token: str):
    if not token or token != request.session.get("csrf"):
        raise HTTPException(status_code=400, detail="Invalid form token. Reload the page and try again.")


def parse_int(value) -> Optional[int]:
    try:
        return int(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def client_filter(value) -> Optional[int]:
    """Returns None for 'all clients', or 400 for a malformed id."""
    if value in (None, ""):
        return None
    parsed = parse_int(value)
    if parsed is None:
        raise HTTPException(status_code=400, detail="Invalid client id.")
    return parsed


def state_code(value: str) -> str:
    digits = "".join(char for char in (value or "") if char.isdigit())
    return digits.zfill(2) if 1 <= len(digits) <= 2 else ""


templates.env.globals["csrf_token"] = csrf_token


# ==========================================
# BLOCK 2: Startup (admin, default client, watcher)
# ==========================================
@app.on_event("startup")
def startup_event():
    db = SessionLocal()
    if not db.query(Staff).first():
        password = os.environ.get("ADMIN_PASSWORD", "admin123")
        db.add(Staff(username="admin", password_hash=pwd_context.hash(password), is_admin=True))
        db.commit()
    if not db.query(Client).first():
        db.add(Client(name="Default CA Client"))
        db.commit()
    for client in db.query(Client).all():
        os.makedirs(WATCHED_DIR / client.name, exist_ok=True)
    db.close()

    threading.Thread(target=watch_folders, daemon=True).start()
    print("Background watcher started...")


# ==========================================
# BLOCK 3: File processing & watched folder
# ==========================================
def get_financial_year(date_str: str) -> str:
    try:
        parsed = datetime.strptime(date_str, "%d-%m-%Y")
        start = parsed.year if parsed.month >= 4 else parsed.year - 1
        return f"{start}-{str(start + 1)[-2:]}"
    except (TypeError, ValueError):
        return "UNKNOWN"


def verify_client(client_id: int, db: Session) -> Client:
    client = db.query(Client).filter(Client.id == client_id).first()
    if not client:
        raise HTTPException(status_code=400, detail="Client does not exist.")
    return client


def get_client_invoice(invoice_id: int, client_id: int, db: Session) -> Invoice:
    verify_client(client_id, db)
    invoice = db.query(Invoice).filter(Invoice.id == invoice_id, Invoice.client_id == client_id).first()
    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice does not exist for this client.")
    return invoice


def save_upload(file: UploadFile) -> Path:
    """Validates extension and size, then stores the file without overwriting."""
    extension = Path(file.filename).suffix.lower()
    if extension not in ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=400, detail=f"'{file.filename}': only PDF, JPG and PNG files are accepted.")

    contents = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(contents) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=400, detail=f"'{file.filename}' is larger than 10 MB.")

    destination = UPLOAD_DIR / Path(file.filename).name
    counter = 1
    while destination.exists():
        destination = UPLOAD_DIR / f"{Path(file.filename).stem}_{counter}{extension}"
        counter += 1
    destination.write_bytes(contents)
    return destination


def process_single_file(file_path: Path, client_id: int) -> bool:
    """Extracts, validates and saves one file. Returns True on success."""
    db = SessionLocal()
    document_id = None
    try:
        document = Document(client_id=client_id, filename=file_path.name,
                            file_type=file_path.suffix.lower().lstrip("."), status="pending")
        db.add(document)
        db.commit()
        db.refresh(document)
        document_id = document.id

        data = extract_invoice(file_path)
        payload = data.model_dump()
        financial_year = get_financial_year(data.date)
        report = run_full_validation(payload, client_id, financial_year, db)

        db.add(Invoice(
            document_id=document.id, client_id=client_id, financial_year=financial_year,
            invoice_no=data.invoice_no, date=data.date, vendor_name=data.vendor_name,
            gstin=data.gstin, place_of_supply=data.place_of_supply,
            taxable_value=data.taxable_value, cgst=data.cgst, sgst=data.sgst,
            igst=data.igst, total=data.total,
            line_items=json.dumps(payload["line_items"]),
            validation_status=report["status"], validation_errors=json.dumps(report["errors"]),
            approved=report["status"] == "Valid",
        ))
        document.status = "processed"
        db.commit()
        print(f"Processed: {file_path.name}")
        return True
    except (KeyboardInterrupt, SystemExit):
        raise
    except BaseException as exc:
        db.rollback()
        print(f"Error processing {file_path.name}: {exc}")
        if document_id is not None:
            failed = db.query(Document).filter(Document.id == document_id).first()
            if failed:
                failed.status = "failed"
                failed.error_message = str(exc).replace(str(Path(__file__).parent), "")[:1000]
                db.commit()
        return False
    finally:
        db.close()


def watch_folders():
    """Polls one folder per client every five seconds."""
    while True:
        try:
            WATCHER_STATE["alive"] = True
            WATCHER_STATE["last_scan"] = datetime.utcnow().isoformat(timespec="seconds")
            db = SessionLocal()
            clients = {client.name.lower(): client.id for client in db.query(Client).all()}
            db.close()
            if not WATCHED_DIR.exists():
                continue
            for client_folder in WATCHED_DIR.iterdir():
                if not client_folder.is_dir() or client_folder.name.lower() not in clients:
                    continue
                processed_dir = client_folder / "processed"
                failed_dir = client_folder / "failed"
                processed_dir.mkdir(exist_ok=True)
                failed_dir.mkdir(exist_ok=True)
                for file_path in client_folder.iterdir():
                    if not file_path.is_file() or file_path.suffix.lower() not in ALLOWED_EXTENSIONS:
                        continue
                    target_dir = processed_dir if process_single_file(file_path, clients[client_folder.name.lower()]) else failed_dir
                    destination = target_dir / file_path.name
                    counter = 1
                    while destination.exists():
                        destination = target_dir / f"{file_path.stem}_{counter}{file_path.suffix}"
                        counter += 1
                    shutil.move(str(file_path), str(destination))
        except Exception as exc:
            print(f"Watcher error: {exc}")
        time.sleep(5)


# ==========================================
# BLOCK 4: Login / logout
# ==========================================
@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    return templates.TemplateResponse("login.html", {"request": request, "error": None})


@app.post("/login")
def login_submit(request: Request, username: str = Form(...), password: str = Form(...),
                 csrf: str = Form(""), db: Session = Depends(get_db)):
    check_csrf(request, csrf)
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
# BLOCK 5: Dashboard, clients and staff
# ==========================================
@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request, client_id: str = None, fy: str = None, status: str = None,
              page: int = 1, rejected: str = None, db: Session = Depends(get_db)):
    require_login(request)
    client = client_filter(client_id)
    clients = db.query(Client).order_by(Client.name).all()

    base = db.query(Invoice)
    if client:
        base = base.filter(Invoice.client_id == client)
    if fy:
        base = base.filter(Invoice.financial_year == fy)

    counts = {
        "total": base.count(),
        "valid": base.filter(Invoice.validation_status == "Valid").count(),
        "review": base.filter(Invoice.validation_status != "Valid").count(),
    }
    query = base
    if status == "valid":
        query = query.filter(Invoice.validation_status == "Valid")
    elif status == "review":
        query = query.filter(Invoice.validation_status != "Valid")

    total = query.count()
    page = max(1, page)
    pages = max(1, (total + PER_PAGE - 1) // PER_PAGE)
    page = min(page, pages)
    invoices = query.order_by(Invoice.id.desc()).offset((page - 1) * PER_PAGE).limit(PER_PAGE).all()

    failed_query = db.query(Document).filter(Document.status == "failed")
    if client:
        failed_query = failed_query.filter(Document.client_id == client)
    failed_docs = failed_query.order_by(Document.id.desc()).limit(10).all()

    doc_query = db.query(Document)
    if client:
        doc_query = doc_query.filter(Document.client_id == client)
    doc_counts = {
        "total": doc_query.count(),
        "processed": doc_query.filter(Document.status == "processed").count(),
        "failed": doc_query.filter(Document.status == "failed").count(),
        "pending": doc_query.filter(Document.status == "pending").count(),
    }
    year_query = db.query(Invoice.financial_year).distinct()
    if client:
        year_query = year_query.filter(Invoice.client_id == client)
    years = sorted({row[0] for row in year_query if row[0]})

    return templates.TemplateResponse("index.html", {
        "request": request, "staff": get_current_staff(request), "invoices": invoices,
        "counts": counts, "clients": clients, "selected_client": client,
        "client_names": {c.id: c.name for c in clients}, "failed_docs": failed_docs,
        "rejected": int(rejected) if rejected and rejected.isdigit() else 0,
        "years": years, "selected_fy": fy or "", "selected_status": status or "",
        "page": page, "pages": pages, "total": total, "watcher": WATCHER_STATE,
        "doc_counts": doc_counts,
    })


@app.get("/clients", response_class=HTMLResponse)
def clients_page(request: Request, db: Session = Depends(get_db)):
    require_login(request)
    clients = db.query(Client).order_by(Client.name).all()
    counts = {c.id: db.query(Invoice).filter(Invoice.client_id == c.id).count() for c in clients}
    return templates.TemplateResponse("clients.html", {
        "request": request, "staff": get_current_staff(request), "clients": clients, "counts": counts,
    })


@app.post("/clients")
def add_client(request: Request, name: str = Form(...), csrf: str = Form(""),
               db: Session = Depends(get_db)):
    require_login(request)
    check_csrf(request, csrf)
    name = name.strip()
    if name and not db.query(Client).filter(Client.name == name).first():
        db.add(Client(name=name))
        db.commit()
        os.makedirs(WATCHED_DIR / name, exist_ok=True)
    return RedirectResponse(url="/clients", status_code=303)


@app.get("/staff", response_class=HTMLResponse)
def staff_page(request: Request, db: Session = Depends(get_db)):
    require_admin(request, db)
    staff = db.query(Staff).order_by(Staff.username).all()
    return templates.TemplateResponse("staff.html", {
        "request": request, "staff": get_current_staff(request), "staff_list": staff,
    })


@app.post("/staff")
def add_staff(request: Request, username: str = Form(...), password: str = Form(...),
              is_admin: str = Form(""), csrf: str = Form(""), db: Session = Depends(get_db)):
    require_admin(request, db)
    check_csrf(request, csrf)
    username = username.strip()
    if username and len(password) >= 6 and not db.query(Staff).filter(Staff.username == username).first():
        db.add(Staff(username=username, password_hash=pwd_context.hash(password), is_admin=bool(is_admin)))
        db.commit()
    return RedirectResponse(url="/staff", status_code=303)


# ==========================================
# BLOCK 6: Upload, review and approval
# ==========================================
@app.post("/upload")
def upload_file(request: Request, files: List[UploadFile] = File(...), client_id: int = Form(...),
                csrf: str = Form(""), db: Session = Depends(get_db)):
    require_login(request)
    check_csrf(request, csrf)
    client = verify_client(client_id, db)
    rejected = []
    for file in files:
        try:
            process_single_file(save_upload(file), client.id)
        except HTTPException as exc:
            rejected.append(exc.detail)
    url = f"/?client_id={client.id}"
    if rejected:
        url += f"&rejected={len(rejected)}"
    return RedirectResponse(url=url, status_code=303)


@app.get("/review/{invoice_id}", response_class=HTMLResponse)
def review_page(invoice_id: int, request: Request, client_id: int, db: Session = Depends(get_db)):
    require_login(request)
    invoice = get_client_invoice(invoice_id, client_id, db)
    document = db.query(Document).filter(Document.id == invoice.document_id).first()
    client = db.query(Client).filter(Client.id == invoice.client_id).first()
    line_items_text = "\n".join(
        f"{item.get('description', '')} | {item.get('quantity', 0):g} | {item.get('rate', 0):.2f}"
        for item in invoice.line_item_list
    )
    return templates.TemplateResponse("review.html", {
        "request": request, "staff": get_current_staff(request), "inv": invoice, "doc": document,
        "client_name": client.name if client else None, "errors": invoice.error_list,
        "doc_url": f"/documents/{invoice.id}?client_id={invoice.client_id}",
        "line_items_text": line_items_text,
    })


@app.post("/review/{invoice_id}")
def save_review(request: Request, invoice_id: int, client_id: int,
                invoice_no: str = Form(...), date: str = Form(...), vendor_name: str = Form(...),
                gstin: str = Form(...), place_of_supply: str = Form(""), line_items: str = Form(""),
                taxable_value: float = Form(...), cgst: float = Form(...), sgst: float = Form(...),
                igst: float = Form(...), total: float = Form(...), csrf: str = Form(""),
                db: Session = Depends(get_db)):
    require_login(request)
    check_csrf(request, csrf)
    invoice = get_client_invoice(invoice_id, client_id, db)
    items = [item.model_dump() for item in parse_line_items(line_items)]
    if line_items.strip() and not items:
        raise HTTPException(status_code=400, detail="Line items must use: description | quantity | rate")
    new_values = {
        "invoice_no": invoice_no.strip(), "date": date.replace("/", "-").strip(),
        "vendor_name": vendor_name.strip(), "gstin": normalize_gstin(gstin.upper()),
        "place_of_supply": state_code(place_of_supply), "taxable_value": taxable_value,
        "cgst": cgst, "sgst": sgst, "igst": igst, "total": total,
        "line_items": json.dumps(items),
    }

    for field, value in new_values.items():
        old_value = getattr(invoice, field)
        if str(old_value) != str(value):
            db.add(AuditLog(invoice_id=invoice.id, field_name=field, old_value=str(old_value),
                            new_value=str(value), changed_by=get_current_staff(request)))
        setattr(invoice, field, value)

    invoice.financial_year = get_financial_year(invoice.date)
    payload = {field: getattr(invoice, field) for field in new_values}
    payload["line_items"] = items
    report = run_full_validation(payload, invoice.client_id, invoice.financial_year, db, exclude_id=invoice.id)
    invoice.validation_status = report["status"]
    invoice.validation_errors = json.dumps(report["errors"])
    if report["status"] != "Valid":
        invoice.approved = False
    db.commit()
    return RedirectResponse(url=f"/review/{invoice_id}?client_id={client_id}", status_code=303)


@app.post("/review/{invoice_id}/approve")
def approve_invoice(request: Request, invoice_id: int, client_id: int = Form(...), csrf: str = Form(""),
                    db: Session = Depends(get_db)):
    require_login(request)
    check_csrf(request, csrf)
    invoice = get_client_invoice(invoice_id, client_id, db)
    if invoice.validation_status != "Valid":
        raise HTTPException(status_code=400, detail="Only valid invoices can be approved.")
    old_value = invoice.approved
    invoice.approved = not invoice.approved
    db.add(AuditLog(invoice_id=invoice.id, field_name="approved", old_value=str(old_value),
                    new_value=str(invoice.approved), changed_by=get_current_staff(request)))
    db.commit()
    return RedirectResponse(url=f"/review/{invoice_id}?client_id={client_id}", status_code=303)


@app.get("/documents/{invoice_id}")
def serve_document(invoice_id: int, client_id: int, request: Request, db: Session = Depends(get_db)):
    """Serves an invoice file only to a logged-in user who selected its client."""
    require_login(request)
    invoice = get_client_invoice(invoice_id, client_id, db)
    document = db.query(Document).filter(Document.id == invoice.document_id).first()
    if not document:
        raise HTTPException(status_code=404, detail="Document is missing.")
    path = UPLOAD_DIR / Path(document.filename).name
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Document file is missing.")
    return FileResponse(path)


# ==========================================
# BLOCK 7: Audit log
# ==========================================
@app.get("/audit", response_class=HTMLResponse)
def audit_logs(request: Request, client_id: str = None, db: Session = Depends(get_db)):
    require_login(request)
    current = get_current_staff(request)
    client = client_filter(client_id)
    account = db.query(Staff).filter(Staff.username == current).first()
    is_admin = bool(account and account.is_admin)

    logs = db.query(AuditLog)
    if client:
        invoice_ids = [row[0] for row in db.query(Invoice.id).filter(Invoice.client_id == client)]
        logs = logs.filter(AuditLog.invoice_id.in_(invoice_ids))
    elif not is_admin:
        logs = logs.filter(AuditLog.changed_by == current)
    logs = logs.order_by(AuditLog.changed_at.desc()).limit(100).all()

    invoice_cache = {}
    enriched = []
    for log in logs:
        if log.invoice_id not in invoice_cache:
            invoice_cache[log.invoice_id] = db.query(Invoice).filter(Invoice.id == log.invoice_id).first()
        invoice = invoice_cache[log.invoice_id]
        enriched.append({
            "log": log,
            "invoice_no": invoice.invoice_no if invoice else "Unknown",
            "client_id": invoice.client_id if invoice else None,
        })

    clients = db.query(Client).order_by(Client.name).all()
    return templates.TemplateResponse("audit.html", {
        "request": request, "staff": current, "logs": enriched, "clients": clients,
        "client_names": {c.id: c.name for c in clients}, "selected_client": client,
    })


# ==========================================
# BLOCK 8: Exports (approved + valid only)
# ==========================================
def export_invoices(db: Session, client_id: int = None, financial_year: str = None):
    query = db.query(Invoice).filter(Invoice.validation_status == "Valid", Invoice.approved.is_(True))
    if client_id:
        query = query.filter(Invoice.client_id == client_id)
    if financial_year:
        query = query.filter(Invoice.financial_year == financial_year)
    return query.order_by(Invoice.id).all()


def _file_response(content: str, media_type: str, filename: str) -> Response:
    return Response(content=content, media_type=media_type,
                    headers={"Content-Disposition": f"attachment; filename={filename}"})


@app.get("/export/csv")
def export_csv(request: Request, client_id: str = None, fy: str = None, db: Session = Depends(get_db)):
    require_login(request)
    invoices = export_invoices(db, client_filter(client_id), fy)
    return _file_response(build_csv(invoices), "text/csv", "approved_invoices.csv")


@app.get("/export/tally")
def export_tally(request: Request, client_id: str = None, fy: str = None, db: Session = Depends(get_db)):
    require_login(request)
    invoices = export_invoices(db, client_filter(client_id), fy)
    return _file_response(build_tally(invoices), "application/xml", "tally_vouchers.xml")


@app.get("/export/register")
def export_register(request: Request, client_id: str = None, fy: str = None, db: Session = Depends(get_db)):
    require_login(request)
    invoices = export_invoices(db, client_filter(client_id), fy)
    return _file_response(build_register(invoices), "text/csv", "purchase_register.csv")


# ==========================================
# BLOCK 9: Health check
# ==========================================
@app.get("/health")
def health(db: Session = Depends(get_db)):
    try:
        client_count = db.query(Client).count()
        db_ok = True
    except Exception as exc:
        client_count, db_ok = 0, False
        print(f"Health check: database unavailable: {exc}")
    watcher_ok = WATCHER_STATE["alive"]
    return JSONResponse(
        status_code=200 if (db_ok and watcher_ok) else 503,
        content={
            "status": "ok" if (db_ok and watcher_ok) else "degraded",
            "database": {"ok": db_ok, "clients": client_count},
            "watcher": {"running": watcher_ok, "last_scan": WATCHER_STATE["last_scan"]},
        },
    )
