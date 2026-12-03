"""Export highlighted or permanently obscured PDFs."""

import io

import pymupdf
from PIL import Image, ImageDraw


def _normalized_rect(word, page_count):
    page_number = word["pagina"]
    c = word["coordenadas"]
    width, height = word["pagina_largura"], word["pagina_altura"]
    x, y, w, h = c["x"], c["y"], c["largura"], c["altura"]
    if (not 1 <= page_number <= page_count or width <= 0 or height <= 0 or x < 0 or y < 0
            or w <= 0 or h <= 0 or x + w > width or y + h > height):
        raise ValueError("Uma marcação possui coordenadas inválidas.")
    return x / width, y / height, (x + w) / width, (y + h) / height


def highlight_pdf(content: bytes, words: list[dict], color=(243 / 255, 203 / 255, 72 / 255)) -> bytes:
    with pymupdf.open(stream=content, filetype="pdf") as document:
        for word in words:
            left, top, right, bottom = _normalized_rect(word, len(document))
            page = document[word["pagina"] - 1]
            rect = pymupdf.Rect(left * page.rect.width, top * page.rect.height,
                                right * page.rect.width, bottom * page.rect.height)
            page.draw_rect(rect * page.derotation_matrix, color=None, fill=color,
                           fill_opacity=0.65, overlay=True)
        return document.tobytes(garbage=3, deflate=True)


def redact_pdf(content: bytes, words: list[dict]) -> bytes:
    """Render each page, paint selected pixels black, and create a new image-only PDF."""
    with pymupdf.open(stream=content, filetype="pdf") as source, pymupdf.open() as output:
        rectangles = [[] for _ in source]
        for word in words:
            rect = _normalized_rect(word, len(source))
            rectangles[word["pagina"] - 1].append(rect)
        for index, page in enumerate(source):
            pixmap = page.get_pixmap(dpi=200, colorspace=pymupdf.csRGB, alpha=False)
            image = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
            draw = ImageDraw.Draw(image)
            for left, top, right, bottom in rectangles[index]:
                draw.rectangle((int(left * image.width), int(top * image.height),
                                int(right * image.width + 0.999), int(bottom * image.height + 0.999)),
                               fill="black")
            data = io.BytesIO()
            image.save(data, format="PNG")
            new_page = output.new_page(width=page.rect.width, height=page.rect.height)
            new_page.insert_image(new_page.rect, stream=data.getvalue())
        return output.tobytes(garbage=4, deflate=True)
