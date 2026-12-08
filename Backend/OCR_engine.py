# Backend/OCR_engine.py
# LiteParse runs locally on CPU. It handles images and scanned PDFs, so the
# same parser is used for both the image path and the PDF OCR fallback.

import traceback

from liteparse import LiteParse

# quiet=True stops native progress prints; a windowed app has no console and a
# failed native print would panic instead of raising a normal Python error.
parser = LiteParse(ocr_enabled=True, quiet=True)


def extract_text(path: str) -> str:
    """Returns the text LiteParse reads from an image or a scanned PDF."""
    try:
        result = parser.parse(path)
        return getattr(result, "text", "") or getattr(result, "markdown", "") or str(result)
    except (KeyboardInterrupt, SystemExit):
        raise
    except BaseException as e:
        # LiteParse is native code and reports a Rust panic as a BaseException,
        # so catch that too or one bad file would take down the upload.
        print(f"OCR Error: {e}\n{traceback.format_exc()}")
        return ""


def extract_text_from_image(image_path: str) -> str:
    """Kept for the image path; delegates to the shared OCR helper."""
    return extract_text(image_path)
