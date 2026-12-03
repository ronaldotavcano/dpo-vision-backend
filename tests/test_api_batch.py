import io
import unittest
import zipfile
from unittest.mock import patch

import pymupdf
from fastapi.testclient import TestClient

from dpo_vision.api.app import app
from dpo_vision.domain.errors import InvalidDocumentError, OcrUnavailableError
from dpo_vision.infrastructure.pdf_export import redact_pdf


def make_pdf(rotation=0):
    with pymupdf.open() as document:
        page = document.new_page(width=200, height=300)
        page.insert_text((20, 30), "Original text")
        page.set_rotation(rotation)
        return document.tobytes()


class FakeProcessor:
    def execute(self, content, prompt):
        if content == b"invalid":
            raise InvalidDocumentError("PDF inválido")
        if content == b"unavailable":
            raise OcrUnavailableError("OCR indisponível")
        with pymupdf.open(stream=content, filetype="pdf") as doc:
            page = doc[0]
            word = {"pagina": 1, "pagina_largura": page.rect.width,
                    "pagina_altura": page.rect.height,
                    "coordenadas": {"x": 40, "y": 60, "largura": 20, "altura": 20}}
        return None, [word]


class BatchApiTest(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    @patch("dpo_vision.api.app.get_processor", return_value=FakeProcessor())
    def test_zip_contains_marked_pdfs_with_unique_names_and_rotations(self, _get_processor):
        files = [("arquivos", ("contrato.pdf", make_pdf(rotation), "application/pdf"))
                 for rotation in (0, 90, 180, 270)]
        response = self.client.post("/tesseract/lote", data={"prompt": "dados"}, files=files)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "application/zip")
        self.assertIn("attachment", response.headers["content-disposition"])
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            self.assertEqual(archive.namelist(), ["contrato-marcado.pdf", "contrato-marcado-2.pdf",
                                                  "contrato-marcado-3.pdf", "contrato-marcado-4.pdf"])
            for name in archive.namelist():
                with pymupdf.open(stream=archive.read(name), filetype="pdf") as pdf:
                    self.assertIn("Original text", pdf[0].get_text())
                    pix = pdf[0].get_pixmap(alpha=False)
                    self.assertNotEqual(pix.pixel(50, 70), (255, 255, 255))
                    self.assertEqual(pix.pixel(10, 100), (255, 255, 255))

    @patch("dpo_vision.api.app.get_processor", return_value=FakeProcessor())
    def test_failures_return_filename_and_no_partial_zip(self, _get_processor):
        for content, status in ((b"invalid", 400), (b"unavailable", 503)):
            files = [("arquivos", ("ok.pdf", make_pdf(), "application/pdf")),
                     ("arquivos", ("falha.pdf", content, "application/pdf"))]
            response = self.client.post("/tesseract/lote", data={"prompt": "dados"}, files=files)
            self.assertEqual(response.status_code, status)
            self.assertIn("falha.pdf", response.json()["detail"])

    def test_invalid_request(self):
        files = [("arquivos", ("a.pdf", b"pdf", "application/pdf"))]
        self.assertEqual(self.client.post("/tesseract/lote", data={"prompt": " "}, files=files).status_code, 400)
        self.assertEqual(self.client.post("/tesseract/lote", data={"prompt": "dados"}).status_code, 422)

    def test_openapi_describes_files_as_binary(self):
        schema = self.client.get("/openapi.json").json()
        body = schema["paths"]["/tesseract/lote"]["post"]["requestBody"]
        reference = body["content"]["multipart/form-data"]["schema"]["$ref"]
        properties = schema["components"]["schemas"][reference.rsplit("/", 1)[-1]]["properties"]
        self.assertEqual(properties["arquivos"]["items"]["format"], "binary")
        self.assertNotIn("modo", properties)

    def test_redaction_removes_text_content(self):
        source = make_pdf()
        with pymupdf.open(stream=source, filetype="pdf") as doc:
            rect = doc[0].search_for("Original")[0]
        word = {"pagina": 1, "pagina_largura": 200, "pagina_altura": 300,
                "coordenadas": {"x": rect.x0, "y": rect.y0,
                                "largura": rect.width, "altura": rect.height}}
        result = redact_pdf(source, [word])
        with pymupdf.open(stream=result, filetype="pdf") as doc:
            self.assertNotIn("Original", doc[0].get_text())
            self.assertEqual(doc[0].get_text(), "")
            image = doc.extract_image(doc[0].get_images()[0][0])
            pix = pymupdf.Pixmap(image["image"])
            self.assertEqual(pix.pixel(int((rect.x0 + rect.width / 2) * 200 / 72),
                                       int((rect.y0 + rect.height / 2) * 200 / 72)), (0, 0, 0))

    @patch("dpo_vision.api.app.get_processor", return_value=FakeProcessor())
    def test_query_controls_color_and_image_only_redaction(self, _get_processor):
        for mode in ("0", "1"):
            files = [("arquivos", ("a.pdf", make_pdf(90), "application/pdf"))]
            response = self.client.post("/tesseract/lote", params={"ocultar": mode, "marcacao_cor": "ff0000"},
                                        data={"prompt": "dados"}, files=files)
            self.assertEqual(response.status_code, 200)
            with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
                with pymupdf.open(stream=archive.read(archive.namelist()[0]), filetype="pdf") as pdf:
                    pix = pdf[0].get_pixmap(alpha=False)
                    pixel = pix.pixel(50, 70)
                    if mode == "1":
                        self.assertEqual(pdf[0].get_text(), "")
                        self.assertEqual(pixel, (0, 0, 0))
                    else:
                        self.assertIn("Original text", pdf[0].get_text())
                        self.assertGreater(pixel[0], pixel[1])

    def test_invalid_query_parameters(self):
        files = [("arquivos", ("a.pdf", make_pdf(), "application/pdf"))]
        for params in ({"ocultar": "2"}, {"marcacao_cor": "red"}):
            response = self.client.post("/tesseract/lote", params=params, data={"prompt": "dados"}, files=files)
            self.assertEqual(response.status_code, 422)

    @patch("dpo_vision.api.app.get_processor", return_value=FakeProcessor())
    def test_legacy_modo_field_does_not_override_ocultar(self, _get_processor):
        files = [("arquivos", ("a.pdf", make_pdf(), "application/pdf"))]
        response = self.client.post("/tesseract/lote", params={"ocultar": "0"},
                                    data={"prompt": "dados", "modo": "ocultar"}, files=files)
        self.assertEqual(response.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            self.assertEqual(archive.namelist(), ["a-marcado.pdf"])


if __name__ == "__main__":
    unittest.main()
