"""Extract an existing PDF text layer only; no OCR or image processing."""


def extract_pdf(path):
    from pypdf import PdfReader

    reader = PdfReader(path)
    if reader.is_encrypted:
        raise ValueError("encrypted_pdf_not_supported")
    pages = []
    empty = 0
    for page in reader.pages:
        text = (page.extract_text(extraction_mode="layout") or "").strip()
        if not text:
            empty += 1
        pages.append(text)
    text = "\n\n".join(p for p in pages if p).strip()
    if not text:
        raise ValueError("pdf_has_no_extractable_text")
    return text + "\n", {"pages": len(pages), "pages_without_text": empty}
