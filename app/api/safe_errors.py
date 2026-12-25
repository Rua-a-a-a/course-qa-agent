"""Sanitize API framework errors without echoing raw input or exception bodies."""
import logging

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

logger = logging.getLogger(__name__)

# Keep the standard OpenAPI HTTPValidationError shape, but never include
# input, ctx, exc.body, arbitrary field names, or parser exception strings.
_VALIDATION_MESSAGES = {
    "missing": "缺少必填参数。",
    "string_type": "参数必须为字符串。",
    "string_too_short": "字符串长度不足。",
    "string_too_long": "字符串超过允许长度。",
    "int_type": "参数必须为整数。",
    "int_parsing": "参数必须为整数。",
    "bool_type": "参数必须为布尔值。",
    "literal_error": "参数取值不符合允许范围。",
    "extra_forbidden": "包含不允许的额外参数。",
    "json_invalid": "请求 JSON 格式错误。",
}
_KNOWN_FIELDS = frozenset({
    "username", "password", "question", "title", "limit", "offset",
    "session_id", "message_id", "citation_index", "document_id", "chunk_id",
    "run_id", "case_id", "scope", "confirm_api_cost", "bad_case_id",
    "verdict", "category", "notes", "reason", "status", "resolution_note",
    "sample_type", "expected_tool", "answer_points", "expected_chapters",
    "expected_pages", "citation_expectation", "acceptance_criteria",
    "confirm_standalone",
})


async def safe_validation_error(request: Request, exc: RequestValidationError):
    detail = []
    for error in exc.errors():
        loc = error.get("loc", ())
        part = loc[0] if loc and loc[0] in ("body", "query", "path", "header", "cookie") else "body"
        field = loc[1] if len(loc) > 1 and isinstance(loc[1], str) and loc[1] in _KNOWN_FIELDS else None
        error_type = error.get("type")
        if error_type not in _VALIDATION_MESSAGES:
            error_type = "value_error"
        detail.append({
            "loc": [part, field] if field else [part],
            "msg": _VALIDATION_MESSAGES.get(error_type, "参数不符合要求，请检查输入格式和取值。"),
            "type": error_type,
        })
    return JSONResponse(status_code=422, content={"detail": detail}, headers={"Cache-Control": "no-store"})


async def safe_api_errors(request: Request, call_next):
    try:
        response = await call_next(request)
    except Exception:
        # Do not re-raise to Uvicorn's raw traceback logger. No exception
        # string, request body, path, authorization header or SDK payload.
        logger.error("API request failed unexpectedly.")
        response = JSONResponse(
            status_code=500,
            content={"detail": "服务内部异常，请检查后端服务配置或稍后重试。"},
        )
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response
