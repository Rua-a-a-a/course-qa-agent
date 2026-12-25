from __future__ import annotations

import hashlib
import os
import shutil
from pathlib import Path, PurePosixPath
from urllib.parse import unquote
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status

from app.api.dependencies import require_admin
from app.api.operation_guard import require_idle_operation
from app.api.document_repository import (
    create_uploaded_document, find_duplicate, get_document,
    get_document_for_processing, list_document_chunks, list_documents,
    replace_document_chunks, restore_document, review_document,
    set_document_processing_state, soft_delete_document, update_document_chunk,
)
from app.config import DATA
from app.document_processing import DocumentParseError, parse_document_file

router = APIRouter(prefix="/admin/documents", tags=["admin documents"])
UPLOAD_DIR = DATA / "uploads"
MAX_UPLOAD_BYTES = 50 * 1024 * 1024
_ALLOWED_EXTENSIONS = {".pdf": "pdf", ".txt": "txt", ".md": "md"}


def _safe_filename(raw: str) -> str:
    decoded = unquote(raw or "").replace("\\", "/")
    name = PurePosixPath(decoded).name.strip()
    if not name or name in {".", ".."} or any(ord(ch) < 32 for ch in name):
        raise HTTPException(status_code=400, detail="文件名无效。")
    if len(name) > 180:
        raise HTTPException(status_code=400, detail="文件名过长，最多180个字符。")
    return name


def _safe_title(raw: str | None, filename: str) -> str:
    value = unquote(raw or "").strip()
    if not value:
        value = Path(filename).stem
    if len(value) > 120 or any(ord(ch) < 32 for ch in value):
        raise HTTPException(status_code=400, detail="资料名称无效，最多120个字符。")
    return value


def _validate_file(path: Path, file_type: str) -> None:
    if file_type == "pdf":
        with path.open("rb") as stream:
            signature = stream.read(8)
        if not signature.startswith(b"%PDF-"):
            raise HTTPException(status_code=415, detail="文件内容不是有效的 PDF。")
        return
    try:
        path.read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(status_code=415, detail="TXT/Markdown 文件必须使用 UTF-8 编码。") from None


@router.get("", summary="管理员查看教材资料列表")
def documents(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=100000),
    include_deleted: bool = Query(default=True),
    _admin: dict = Depends(require_admin),
):
    return list_documents(limit=limit, offset=offset, include_deleted=include_deleted)


@router.post("/upload", status_code=status.HTTP_201_CREATED, summary="上传待处理教材资料")
async def upload_document(
    request: Request,
    x_filename: str = Header(..., alias="X-Filename"),
    x_document_title: str | None = Header(default=None, alias="X-Document-Title"),
    admin: dict = Depends(require_admin),
):
    filename = _safe_filename(x_filename)
    suffix = Path(filename).suffix.lower()
    file_type = _ALLOWED_EXTENSIONS.get(suffix)
    if file_type is None:
        raise HTTPException(status_code=415, detail="仅支持 PDF、TXT 和 Markdown（.md）文件。")
    title = _safe_title(x_document_title, filename)

    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > MAX_UPLOAD_BYTES:
                raise HTTPException(status_code=413, detail="文件超过50 MB上传限制。")
        except ValueError:
            raise HTTPException(status_code=400, detail="Content-Length 无效。") from None

    temp_dir = UPLOAD_DIR / ".tmp"
    temp_dir.mkdir(parents=True, exist_ok=True)
    temp_path = temp_dir / f"{uuid4().hex}.uploading"
    digest = hashlib.sha256()
    size = 0
    try:
        with temp_path.open("xb") as stream:
            async for block in request.stream():
                if not block:
                    continue
                size += len(block)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(status_code=413, detail="文件超过50 MB上传限制。")
                digest.update(block)
                stream.write(block)
            stream.flush()
            os.fsync(stream.fileno())
        if size == 0:
            raise HTTPException(status_code=400, detail="不能上传空文件。")
        _validate_file(temp_path, file_type)
        file_sha256 = digest.hexdigest()
        duplicate = find_duplicate(file_sha256)
        if duplicate:
            state = "已删除" if duplicate.get("status") == "deleted" else "已存在"
            raise HTTPException(
                status_code=409,
                detail={
                    "message": f"该文件内容{state}，不需要重复导入。",
                    "existing_document_id": duplicate["id"],
                    "existing_status": duplicate.get("status"),
                    "suggestion": "请在资料列表中查看或恢复已有记录。",
                },
            )

        document_id = uuid4().hex
        target_dir = UPLOAD_DIR / document_id
        target_dir.mkdir(parents=True, exist_ok=False)
        target_path = target_dir / filename
        os.replace(temp_path, target_path)
        relative_path = (Path("data") / "uploads" / document_id / filename).as_posix()
        try:
            document = create_uploaded_document(
                document_id=document_id,
                filename=filename,
                file_type=file_type,
                file_path=relative_path,
                file_size_bytes=size,
                file_sha256=file_sha256,
                document_title=title,
                uploaded_by=admin["id"],
            )
        except FileExistsError as exc:
            shutil.rmtree(target_dir, ignore_errors=True)
            duplicate_row = exc.args[0] if exc.args else {}
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "该文件内容已存在，不需要重复导入。",
                    "existing_document_id": duplicate_row.get("id"),
                    "existing_status": duplicate_row.get("status"),
                },
            ) from None
        except Exception:
            shutil.rmtree(target_dir, ignore_errors=True)
            raise
        return {
            "message": "资料上传成功，等待文本解析与人工审核。",
            "document": document,
        }
    finally:
        temp_path.unlink(missing_ok=True)


@router.get("/{document_id}", summary="管理员查看教材资料详情")
def document_detail(document_id: str, _admin: dict = Depends(require_admin)):
    item = get_document(document_id)
    if item is None:
        raise HTTPException(status_code=404, detail="教材资料不存在。")
    return item


@router.delete("/{document_id}", dependencies=[Depends(require_admin), Depends(require_idle_operation)], summary="逻辑删除教材资料")
def delete_document(document_id: str, _admin: dict = Depends(require_admin)):
    try:
        item = soft_delete_document(document_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    if item is None:
        raise HTTPException(status_code=404, detail="教材资料不存在。")
    from app.managed_index import retry_cleanup
    cleanup = retry_cleanup(document_id)
    return {"message": "资料已逻辑删除；检索立即排除，向量同步结果见 cleanup。",
            "document": get_document(document_id), "cleanup": cleanup}


@router.post("/{document_id}/restore", dependencies=[Depends(require_admin), Depends(require_idle_operation)], summary="恢复已逻辑删除的教材资料")
def restore_deleted_document(document_id: str, _admin: dict = Depends(require_admin)):
    try:
        item = restore_document(document_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    if item is None:
        raise HTTPException(status_code=404, detail="教材资料不存在。")
    return {
        "message": "资料记录已恢复，但尚未设为当前有效版本；需要重新检查并同步索引后发布。",
        "document": item,
    }

@router.post("/{document_id}/process", summary="解析教材文本并生成待审核 Chunk")
def process_document(document_id: str, _admin: dict = Depends(require_admin)):
    document = get_document_for_processing(document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="教材资料不存在。")
    if document["status"] != "active":
        raise HTTPException(status_code=409, detail="已删除的资料不能解析。")
    if document["source_kind"] != "upload":
        raise HTTPException(status_code=409, detail="基准语料不通过上传解析流程处理。")
    if document["is_current"] or document["published_at"]:
        raise HTTPException(status_code=409, detail="已发布的当前版本不能重新解析。")
    if document["review_status"] == "accepted":
        raise HTTPException(status_code=409, detail="已通过审核的资料不能重新解析；如需修改，请编辑 Chunk 后重新审核。")

    # Resolve only the application-managed upload location; never trust a client path.
    source_path = (UPLOAD_DIR / document_id / document["filename"]).resolve()
    try:
        source_path.relative_to(UPLOAD_DIR.resolve())
    except ValueError:
        raise HTTPException(status_code=400, detail="资料文件路径无效。") from None
    if not source_path.is_file():
        set_document_processing_state(document_id, "failed", "上传的原始文件不存在。")
        raise HTTPException(status_code=404, detail="上传的原始文件不存在。")

    set_document_processing_state(document_id, "processing")
    try:
        parsed = parse_document_file(
            source_path,
            file_type=document["file_type"],
            document_id=document_id,
            source_title=document["document_title"],
            source_file=document["filename"],
            source_pdf_sha256=document.get("source_pdf_sha256"),
        )
        saved = replace_document_chunks(document_id, parsed["chunks"])
    except DocumentParseError as exc:
        set_document_processing_state(document_id, "failed", str(exc))
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except (KeyError, ValueError) as exc:
        set_document_processing_state(document_id, "failed", str(exc))
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except Exception as exc:
        set_document_processing_state(document_id, "failed", f"文本处理失败：{type(exc).__name__}")
        raise HTTPException(status_code=500, detail="文本处理失败，请检查服务端日志。") from None

    return {
        "message": "文本解析完成，Chunk 已保存为待审核状态；尚未发布，也未写入向量索引。",
        "document_id": document_id,
        "chunk_count": saved["chunk_count"],
        "rag_ready_count": saved["rag_ready_count"],
        "needs_review_count": saved["needs_review_count"],
        "source_page_count": parsed["source_page_count"],
        "warnings": parsed["warnings"],
        "review_status": "pending_review",
        "published": False,
    }


@router.get("/{document_id}/chunks", summary="查看教材 Chunk 和审核信息")
def document_chunks(
    document_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=100000),
    _admin: dict = Depends(require_admin),
):
    result = list_document_chunks(document_id, limit=limit, offset=offset)
    if result is None:
        raise HTTPException(status_code=404, detail="教材资料不存在。")
    return result


@router.patch("/{document_id}/chunks/{chunk_id}", summary="编辑待审核 Chunk")
def edit_document_chunk(
    document_id: str,
    chunk_id: str,
    changes: dict,
    _admin: dict = Depends(require_admin),
):
    try:
        item = update_document_chunk(document_id, chunk_id, changes)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    if item is None:
        raise HTTPException(status_code=404, detail="教材资料或 Chunk 不存在。")
    return {
        "message": "Chunk 已更新；该资料需要重新审核。",
        "chunk": item,
        "review_status": "pending_review",
    }


@router.post("/{document_id}/review", summary="通过或驳回教材内容审核")
def review_document_content(
    document_id: str,
    payload: dict,
    _admin: dict = Depends(require_admin),
):
    decision = payload.get("decision") if isinstance(payload, dict) else None
    try:
        result = review_document(document_id, decision)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    if result is None:
        raise HTTPException(status_code=404, detail="教材资料不存在。")
    return {
        "message": "审核通过；资料尚未发布，仍需后续索引同步。" if decision == "accept" else "资料已驳回，可修改后重新审核。",
        **result,
    }



@router.post("/{document_id}/publish", dependencies=[Depends(require_admin), Depends(require_idle_operation)], summary="向量化并发布已审核资料")
def publish(document_id: str, _admin: dict = Depends(require_admin)):
    from app.managed_index import publish_document
    try:
        return publish_document(document_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="教材资料不存在。") from None
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except Exception:
        raise HTTPException(status_code=503, detail="索引发布失败，请检查本地模型和向量库后重试；原有效版本保留。") from None


@router.post("/{document_id}/retry-cleanup", dependencies=[Depends(require_admin), Depends(require_idle_operation)], summary="重试历史或已删除资料的向量清理")
def retry_document_cleanup(document_id: str, _admin: dict = Depends(require_admin)):
    from app.managed_index import retry_cleanup
    try:
        return retry_cleanup(document_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="教材资料不存在。") from None
