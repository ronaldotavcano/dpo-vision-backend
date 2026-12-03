"""Export PDFs with the same default highlights used by the frontend."""

import pymupdf


def highlight_pdf(content: bytes, words: list[dict]) -> bytes:
    with pymupdf.open(stream=content, filetype="pdf") as document:
        for word in words:
            page = document[word["pagina"] - 1]
            coords = word["coordenadas"]
            width, height = word["pagina_largura"], word["pagina_altura"]
            x, y = coords["x"], coords["y"]
            w, h = coords["largura"], coords["altura"]
            if (width <= 0 or height <= 0 or x < 0 or y < 0 or w <= 0 or h <= 0
                    or x + w > width or y + h > height):
                raise ValueError("Uma marcação possui coordenadas inválidas.")
            display = page.rect
            rect = pymupdf.Rect(x / width * display.width, y / height * display.height,
                                (x + w) / width * display.width, (y + h) / height * display.height)
            rect = rect * page.derotation_matrix
            page.draw_rect(rect, color=None, fill=(243 / 255, 203 / 255, 72 / 255),
                           fill_opacity=0.65, overlay=True)
        return document.tobytes(garbage=3, deflate=True)


def redact_pdf(content: bytes, words: list[dict]) -> bytes:
    """Permanently remove content within OCR word rectangles."""
    with pymupdf.open(stream=content, filetype="pdf") as document:
        pages = set()
        for word in words:
            page = document[word["pagina"] - 1]
            c = word["coordenadas"]
            width, height = word["pagina_largura"], word["pagina_altura"]
            x, y, w, h = c["x"], c["y"], c["largura"], c["altura"]
            if (width <= 0 or height <= 0 or x < 0 or y < 0 or w <= 0 or h <= 0
                    or x + w > width or y + h > height):
                raise ValueError("Uma marcação possui coordenadas inválidas.")
            display = page.rect
            rect = pymupdf.Rect(x / width * display.width, y / height * display.height,
                                (x + w) / width * display.width, (y + h) / height * display.height)
            page.add_redact_annot(rect * page.derotation_matrix, fill=(0, 0, 0))
            pages.add(word["pagina"] - 1)
        for index in pages:
            document[index].apply_redactions()
        return document.tobytes(garbage=4, deflate=True)
