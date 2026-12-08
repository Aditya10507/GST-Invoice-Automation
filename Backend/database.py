# Backend/database.py

import json
from datetime import datetime
from sqlalchemy import create_engine, Column, Integer, String, Float, DateTime, Text, ForeignKey, Boolean, text
from sqlalchemy.orm import declarative_base, sessionmaker

from config import DB_PATH

engine = create_engine(f"sqlite:///{DB_PATH.as_posix()}", connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

class Staff(Base):
    __tablename__ = "staff"
    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, unique=True, index=True)
    password_hash = Column(String)
    is_admin = Column(Boolean, default=False)

class Client(Base):
    __tablename__ = "clients"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, index=True)
    created_at = Column(DateTime, default=datetime.utcnow)

class Document(Base):
    __tablename__ = "documents"
    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("clients.id"), index=True)
    filename = Column(String)
    file_type = Column(String)
    status = Column(String, default="pending")
    error_message = Column(Text)
    uploaded_at = Column(DateTime, default=datetime.utcnow)

class Invoice(Base):
    __tablename__ = "invoices"
    id = Column(Integer, primary_key=True, index=True)
    document_id = Column(Integer, ForeignKey("documents.id"))
    client_id = Column(Integer, ForeignKey("clients.id"), index=True)
    financial_year = Column(String, index=True)
    invoice_no = Column(String, index=True)
    date = Column(String)
    vendor_name = Column(String)
    gstin = Column(String, index=True)
    taxable_value = Column(Float)
    cgst = Column(Float)
    sgst = Column(Float)
    igst = Column(Float)
    total = Column(Float)
    place_of_supply = Column(String, default="")
    line_items = Column(Text, default="[]")
    validation_status = Column(String, default="pending")
    validation_errors = Column(Text, default="[]")
    approved = Column(Boolean, default=False)

    @property
    def error_list(self):
        try:
            return json.loads(self.validation_errors or "[]")
        except (TypeError, ValueError):
            return []

    @property
    def line_item_list(self):
        try:
            return json.loads(self.line_items or "[]")
        except (TypeError, ValueError):
            return []

class AuditLog(Base):
    __tablename__ = "audit_logs"
    id = Column(Integer, primary_key=True, index=True)
    invoice_id = Column(Integer, ForeignKey("invoices.id"))
    field_name = Column(String)
    old_value = Column(String)
    new_value = Column(String)
    changed_by = Column(String, default="system")
    changed_at = Column(DateTime, default=datetime.utcnow)

Base.metadata.create_all(bind=engine)

# create_all() never changes an existing table, so add columns introduced after
# the first release in place (SQLite has no migration tool in this project).
def ensure_column(table: str, column: str, ddl_type: str) -> bool:
    """Adds a column if it is missing. Returns True when it was added."""
    with engine.begin() as conn:
        existing = {row[1] for row in conn.execute(text(f"PRAGMA table_info({table})"))}
        if column in existing:
            return False
        conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl_type}"))
        return True

try:
    ensure_column("documents", "error_message", "TEXT")
    ensure_column("invoices", "place_of_supply", "TEXT DEFAULT ''")
    ensure_column("invoices", "line_items", "TEXT DEFAULT '[]'")
    # Existing clean invoices were already exportable before approval existed.
    if ensure_column("invoices", "approved", "INTEGER DEFAULT 0"):
        with engine.begin() as conn:
            conn.execute(text("UPDATE invoices SET approved = 1 WHERE validation_status = 'Valid'"))
except Exception as e:
    print(f"Could not update the database schema: {e}")