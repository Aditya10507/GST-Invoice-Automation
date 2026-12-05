# Backend/database.py

import json
from datetime import datetime
from sqlalchemy import create_engine, Column, Integer, String, Float, DateTime, Text, ForeignKey, Boolean
from sqlalchemy.orm import declarative_base, sessionmaker

engine = create_engine("sqlite:///./gst_inbox.db", connect_args={"check_same_thread": False})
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
    validation_status = Column(String, default="pending")
    validation_errors = Column(Text, default="[]")

    @property
    def error_list(self):
        if not self.validation_errors:
            return []
        return json.loads(self.validation_errors)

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