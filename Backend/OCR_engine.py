# Backend/OCR_engine.py
from liteparse import LiteParse

# LiteParse runs on CPU; enable OCR for scanned images
parser = LiteParse(ocr_enabled=True)

def extract_text_from_image(image_path: str) -> str:
    """Extracts text from an image using LlamaIndex's OCRia-nano-1 via LiteParse."""
    try:
        # Parse the image file
        result = parser.parse(image_path)
        
        # LiteParse typically returns a structured object or markdown.
        # We extract the text content.
        if hasattr(result, 'text'):
            return result.text
        elif hasattr(result, 'markdown'):
            return result.markdown
        else:
            # Fallback: convert result to string
            return str(result)
            
    except Exception as e:
        print(f"OCRia-nano-1 Error: {e}")
        return ""