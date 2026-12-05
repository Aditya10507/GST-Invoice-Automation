# Datasets/generate_data.py

import os
import random
from faker import Faker
from fpdf import FPDF
import fitz  # PyMuPDF
from PIL import Image, ImageFilter, ImageEnhance

fake = Faker('en_IN')
OUTPUT_DIR = "synthetic_invoices"
os.makedirs(OUTPUT_DIR, exist_ok=True)


# ==========================================
# BLOCK 1: GSTIN Checksum Calculator
# ==========================================
def calculate_gstin_checksum(first_14_chars: str) -> str:
    """Calculates the correct 15th character for a given 14-character GSTIN base."""
    char_map = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    weights = [2, 1, 2, 1, 2, 1, 2, 1, 2, 1, 2, 1, 2, 1]
    
    total_sum = 0
    for i in range(14):
        val = char_map.index(first_14_chars[i].upper())
        total_sum += val * weights[i]
        
    checksum_val = (36 - (total_sum % 36)) % 36
    return char_map[checksum_val]


# ==========================================
# BLOCK 1.5: Text Sanitizer for PDF
# ==========================================
def sanitize_for_pdf(text):
    """Removes special characters that standard PDF fonts cannot print."""
    if not text:
        return ""
    # Replace curly quotes with straight quotes
    text = text.replace('\u2019', "'").replace('\u2018', "'")
    text = text.replace('\u201c', '"').replace('\u201d', '"')
    # Remove any other weird characters
    return text.encode('latin-1', 'ignore').decode('latin-1')



# ==========================================
# BLOCK 2: Generate Base Invoice Data
# ==========================================
def generate_invoice_data(idx):
    """Generates invoice data and intentionally plants specific errors."""
    state_code = f"{random.randint(1, 36):02d}"
    
    # Create a 14-character base for the GSTIN
    gstin_base = f"{state_code}AAAAA1234A1Z"
    
    # Calculate the mathematically correct 15th character
    correct_checksum = calculate_gstin_checksum(gstin_base)
    valid_gstin = gstin_base + correct_checksum
    
    # Base valid data
    data = {
        "invoice_no": f"INV-{random.randint(1000, 9999)}",
        "date": fake.date_this_year().strftime("%d-%m-%Y"),
        "vendor_name": fake.company(),
        "gstin": valid_gstin, # Starts as perfectly valid
        "items": [{"desc": fake.word(), "qty": random.randint(1, 10), "rate": random.randint(100, 5000)}],
        "taxable_value": 0,
        "cgst": 0, "sgst": 0, "igst": 0,
        "total": 0,
        "is_intra_state": random.choice([True, False]),
        "error_type": "None"
    }
    
    # Calculate base math
    data["taxable_value"] = sum(i["qty"] * i["rate"] for i in data["items"])
    tax_rate = 0.18 # 18% GST
    
    if data["is_intra_state"]:
        data["cgst"] = round(data["taxable_value"] * tax_rate / 2, 2)
        data["sgst"] = round(data["taxable_value"] * tax_rate / 2, 2)
    else:
        data["igst"] = round(data["taxable_value"] * tax_rate, 2)
        
    data["total"] = round(data["taxable_value"] + data["cgst"] + data["sgst"] + data["igst"], 2)

    # --- PLANT ERRORS ---
    if idx % 10 == 0: # 10% Invalid GSTIN checksum
        # Break the valid checksum by changing the last character
        data["gstin"] = valid_gstin[:-1] + "X" 
        data["error_type"] = "Invalid GSTIN"
        
    elif idx % 10 == 1: # 10% Tax Split Mismatch
        if data["is_intra_state"]:
            data["igst"] = data["cgst"] + data["sgst"]
            data["cgst"] = 0; data["sgst"] = 0
            data["error_type"] = "Tax Split Mismatch"
            
    elif idx % 10 == 2: # 10% Math Error
        data["total"] = data["total"] + random.randint(50, 500)
        data["error_type"] = "Math Error"
        
    elif idx % 25 == 0: # 4% Duplicate
        data["invoice_no"] = "INV-1001" 
        data["error_type"] = "Duplicate"

    return data


# ==========================================
# BLOCK 3: Create Clean PDF
# ==========================================
def create_pdf(data, filepath):
    """Creates a clean text PDF using fpdf2."""
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=12)
    
    pdf.cell(0, 10, f"TAX INVOICE: {data['invoice_no']}", ln=True, align="C")
    pdf.ln(5)
    pdf.cell(0, 10, f"Date: {data['date']}", ln=True)
    
    # USE THE SANITIZER HERE
    safe_vendor = sanitize_for_pdf(data['vendor_name'])
    pdf.cell(0, 10, f"Vendor: {safe_vendor}", ln=True)
    
    pdf.cell(0, 10, f"GSTIN: {data['gstin']}", ln=True)
    pdf.ln(5)
    
    pdf.cell(0, 10, "Item | Qty | Rate", ln=True)
    for item in data["items"]:
        # AND HERE
        safe_desc = sanitize_for_pdf(item['desc'])
        pdf.cell(0, 10, f"{safe_desc} | {item['qty']} | {item['rate']}", ln=True)
        
    pdf.ln(5)
    pdf.cell(0, 10, f"Taxable Value: {data['taxable_value']}", ln=True)
    pdf.cell(0, 10, f"CGST: {data['cgst']} | SGST: {data['sgst']} | IGST: {data['igst']}", ln=True)
    pdf.cell(0, 10, f"TOTAL: {data['total']}", ln=True)
    
    pdf.output(filepath)

# ==========================================
# BLOCK 4: Create Noisy Scanned Image
# ==========================================
def create_noisy_image(pdf_path, img_path):
    """Converts PDF to image and adds scanner/phone noise."""
    doc = fitz.open(pdf_path)
    page = doc[0]
    pix = page.get_pixmap(matrix=fitz.Matrix(1.5, 1.5)) 
    img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
    
    if random.choice([True, False]):
        img = img.filter(ImageFilter.GaussianBlur(radius=1))
    if random.choice([True, False]):
        img = ImageEnhance.Contrast(img).enhance(0.8)
    if random.choice([True, False]):
        angle = random.randint(-3, 3)
        img = img.rotate(angle, fillcolor=(255, 255, 255))
        
    img.save(img_path)
    doc.close()


# ==========================================
# BLOCK 5: Main Execution Loop
# ==========================================
def main():
    print("Generating 150 synthetic invoices...")
    for i in range(1, 151):
        data = generate_invoice_data(i)
        
        pdf_path = os.path.join(OUTPUT_DIR, f"invoice_{i:03d}.pdf")
        create_pdf(data, pdf_path)
        
        if i % 2 == 0:
            img_path = os.path.join(OUTPUT_DIR, f"invoice_{i:03d}_scan.jpg")
            create_noisy_image(pdf_path, img_path)
            
        if i % 20 == 0:
            print(f"Generated {i}/150...")
            
    print("Done! Check the 'synthetic_invoices' folder.")

if __name__ == "__main__":
    main()