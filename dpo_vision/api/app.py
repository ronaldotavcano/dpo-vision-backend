import io
import re
import zipfile
from pathlib import Path, PureWindowsPath
from typing import Literal

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from dpo_vision.application.ocr import AnalyzeDocument
from dpo_vision.domain.errors import InvalidDocumentError, OcrUnavailableError, SemanticSearchUnavailableError
from dpo_vision.infrastructure.gemini import GeminiSemanticSearch
from dpo_vision.infrastructure.ocr import TesseractPdfProcessor
from dpo_vision.infrastructure.pdf_export import highlight_pdf, redact_pdf

load_dotenv(Path(__file__).resolve().parents[2] / ".env")

app = FastAPI(title="API Tesseract")


def get_processor() -> AnalyzeDocument:
    return AnalyzeDocument(TesseractPdfProcessor(), GeminiSemanticSearch())


@app.post("/tesseract")
async def executar_tesseract(arquivo: UploadFile, prompt: str = Form(...)):
    try:
        if not prompt.strip():
            raise HTTPException(status_code=400, detail="O prompt não pode estar vazio.")
        content = await arquivo.read()
        result, words = await run_in_threadpool(get_processor().execute, content, prompt)
    except InvalidDocumentError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except OcrUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except SemanticSearchUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    finally:
        await arquivo.close()
    return {"mensagem": "Arquivo processado.", "nome_arquivo": arquivo.filename,
            "dados": result.as_tsv(), "palavras_selecionadas": words}


@app.post("/tesseract/lote", response_class=Response,
          responses={200: {"content": {"application/zip": {"schema": {"type": "string", "format": "binary"}}},
                           "description": "ZIP com os PDFs marcados"}})
async def executar_tesseract_lote(
    arquivos: list[UploadFile] = File(
        ..., json_schema_extra={"items": {"type": "string", "format": "binary"}}
    ),
    prompt: str = Form(...),
    modo: str | None = Form(None),
    ocultar: Literal["0", "1"] = Query("0"),
    marcacao_cor: str = Query("f3cb48", pattern=r"^#?[0-9a-fA-F]{6}$"),
):
    try:
        if not prompt.strip():
            raise HTTPException(status_code=400, detail="O prompt não pode estar vazio.")
        if modo is not None:
            raise HTTPException(status_code=400, detail="O campo modo foi substituído pelo parâmetro ocultar na URL.")
        color_hex = marcacao_cor.lstrip("#")
        color = tuple(int(color_hex[index:index + 2], 16) / 255 for index in (0, 2, 4))
        output = io.BytesIO()
        used_names = set()
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
            for arquivo in arquivos:
                filename = PureWindowsPath((arquivo.filename or "documento.pdf").replace("/", "\\")).name
                stem = re.sub(r'[\x00-\x1f<>:"/\\|?*]', "_", Path(filename).stem).strip(" .") or "documento"
                label = "ocultado" if ocultar == "1" else "marcado"
                name = f"{stem}-{label}.pdf"
                suffix = 2
                while name.casefold() in used_names:
                    name = f"{stem}-{label}-{suffix}.pdf"
                    suffix += 1
                used_names.add(name.casefold())
                content = await arquivo.read()
                try:
                    _, words = await run_in_threadpool(get_processor().execute, content, prompt)
                    if ocultar == "1":
                        marked = await run_in_threadpool(redact_pdf, content, words)
                    else:
                        marked = await run_in_threadpool(highlight_pdf, content, words, color)
                except InvalidDocumentError as exc:
                    raise HTTPException(status_code=400, detail=f"{filename}: {exc}") from exc
                except (OcrUnavailableError, SemanticSearchUnavailableError) as exc:
                    raise HTTPException(status_code=503, detail=f"{filename}: {exc}") from exc
                archive.writestr(name, marked)
        return Response(content=output.getvalue(), media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="documentos-{label}s.zip"'})
    finally:
        for arquivo in arquivos:
            await arquivo.close()
