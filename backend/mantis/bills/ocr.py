"""Step 1: turn an uploaded bill into plain text. No LLM involved.

- PDFs from a patient portal usually carry a text layer: read it directly.
- Scanned PDFs and phone photos have no text: run Tesseract OCR on the image.
"""

from __future__ import annotations

import io

PDF = "application/pdf"
IMAGES = {"image/png", "image/jpeg", "image/webp", "image/gif"}
MAX_PAGES = 15
# Fewer than this many characters on a PDF page means it's a scan, so OCR it.
MIN_TEXT_CHARS = 40
OCR_DPI = 300
OCR_WIDTH = 2800  # pixels; a letter page at roughly 330 dpi


class UnsupportedFile(ValueError):
    pass


class OCRUnavailable(RuntimeError):
    pass


def bill_text(data: bytes, media_type: str) -> str:
    if media_type == PDF:
        return _pdf_text(data)
    if media_type in IMAGES:
        from PIL import Image

        return _ocr(Image.open(io.BytesIO(data)))
    raise UnsupportedFile("Upload a PDF, PNG, JPEG, WEBP or GIF of your bill.")


def _pdf_text(data: bytes) -> str:
    import pypdfium2 as pdfium

    try:
        pdf = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as e:
        raise UnsupportedFile("That PDF couldn't be opened. Is it password protected?") from e
    pages = []
    for i in range(min(len(pdf), MAX_PAGES)):
        page = pdf[i]
        text = page.get_textpage().get_text_range()
        if len(text.strip()) < MIN_TEXT_CHARS:
            text = _ocr(page.render(scale=OCR_DPI / 72).to_pil())
        pages.append(text)
    return "\n".join(pages).replace("\r\n", "\n").replace("\r", "\n")


def _ocr(image) -> str:
    import pytesseract
    from PIL import Image, ImageOps

    image = ImageOps.exif_transpose(image)  # phone photos are often stored sideways
    image = ImageOps.grayscale(image)
    # Stretch dim, grey photos to full black-on-white; small print reads much better.
    image = ImageOps.autocontrast(image, cutoff=2)
    if image.width < OCR_WIDTH:  # Tesseract likes text ~30px tall: enlarge small photos
        scale = OCR_WIDTH / image.width
        image = image.resize((OCR_WIDTH, int(image.height * scale)), Image.LANCZOS)
    try:
        # --psm 6: treat the page as one block of text, which keeps table rows together.
        return pytesseract.image_to_string(image, config="--psm 6")
    except pytesseract.TesseractNotFoundError as e:
        raise OCRUnavailable(
            "Text recognition isn't installed on this server (tesseract). "
            "Upload a PDF downloaded from your patient portal instead."
        ) from e
