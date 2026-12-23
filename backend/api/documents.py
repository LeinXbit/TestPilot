from __future__ import annotations

import io
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, UploadFile
from pypdf import PdfReader

from backend.database.models import Document
from backend.database.session import session_scope

router = APIRouter(prefix="/api/documents", tags=["documents"])

TEXT_SUFFIXES = {".md", ".markdown", ".txt"}
PDF_SUFFIXES = {".pdf"}


def extract_text(filename: str, data: bytes) -> str:
    suffix = Path(filename).suffix.lower()
    if suffix in TEXT_SUFFIXES:
        for encoding in ("utf-8-sig", "utf-8", "gb18030"):
            try:
                return data.decode(encoding)
            except UnicodeDecodeError:
                continue
        raise ValueError("无法解码文本文件，请使用 UTF-8 编码")
    if suffix in PDF_SUFFIXES:
        try:
            reader = PdfReader(io.BytesIO(data))
            text = "\n".join((page.extract_text() or "") for page in reader.pages).strip()
        except Exception as exc:  # noqa: BLE001
            raise ValueError(f"PDF 解析失败：{exc}") from exc
        if not text:
            raise ValueError("PDF 中未提取到文本（可能是扫描件）")
        return text
    raise ValueError("仅支持 .md / .txt / .pdf 文档")


@router.post("", status_code=201)
async def upload_document(file: UploadFile = File(...)) -> dict:
    filename = file.filename or "requirement.txt"
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="文件内容为空")
    if len(data) > 5 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="文件超过 5MB 限制")
    try:
        text = extract_text(filename, data).strip()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not text:
        raise HTTPException(status_code=400, detail="文档内容为空")
    with session_scope() as session:
        document = Document(filename=filename, content_type=file.content_type or "text/plain", text=text)
        session.add(document)
        session.flush()
        document_id = document.id
    return {"document_id": document_id, "filename": filename, "chars": len(text)}