from __future__ import annotations

from time import perf_counter

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, status

from app.agent.conversation import ConversationAgent
from app.api.agent_provider import get_react_agent
from app.api.dependencies import require_student
from app.api.operation_guard import require_idle_operation
from app.api.repositories import (
    clear_session_messages, create_session, delete_session, get_messages,
    save_error_trace, save_success_trace, session_belongs_to_user, list_sessions,
)
from app.api.schemas import (
    ChatResponse, MessagePublic, SendMessageRequest, SessionCreateRequest, SessionPublic,
)
from app.api.session_store import SQLiteSessionStore
from app.api.visual_resources import get_cited_image
from fastapi.responses import Response

router = APIRouter(prefix="/sessions", tags=["sessions and chat"])


@router.get("", response_model=list[SessionPublic], summary="列出当前用户会话")
def get_sessions(
    limit: int = Query(default=50, ge=1, le=100),
    user: dict = Depends(require_student),
):
    return list_sessions(user["id"], limit)


@router.post("", response_model=SessionPublic, status_code=status.HTTP_201_CREATED, summary="创建会话")
def post_session(payload: SessionCreateRequest, user: dict = Depends(require_student)):
    return create_session(user["id"], payload.title)


@router.get("/{session_id}/messages", response_model=list[MessagePublic], summary="读取会话消息")
def get_session_messages(
    session_id: str,
    limit: int = Query(default=100, ge=1, le=200),
    user: dict = Depends(require_student),
):
    messages = get_messages(session_id, user["id"], limit)
    if messages is None:
        raise HTTPException(status_code=404, detail="会话不存在。")
    return messages


@router.get("/{session_id}/messages/{message_id}/visuals/{citation_index}", summary="读取当前学生已引用的教材原图")
def get_message_visual(
    session_id: str,
    message_id: int = Path(ge=1, le=2**63-1),
    citation_index: int = Path(ge=0, le=100000),
    user: dict = Depends(require_student),
):
    image = get_cited_image(user["id"], session_id, message_id, citation_index)
    if image is None:
        raise HTTPException(status_code=404, detail="教材图片不存在或不可访问。")
    data, media = image
    return Response(content=data, media_type=media, headers={
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
    })


@router.post("/{session_id}/messages", response_model=ChatResponse, dependencies=[Depends(require_student), Depends(require_idle_operation)], summary="提交问题并调用课程问答 Agent")
def post_session_message(
    session_id: str,
    payload: SendMessageRequest,
    request: Request,
    user: dict = Depends(require_student),
):
    if not session_belongs_to_user(session_id, user["id"]):
        raise HTTPException(status_code=404, detail="会话不存在。")

    started = perf_counter()
    store = SQLiteSessionStore(user["id"])
    try:
        agent = get_react_agent(request)
        conversation = ConversationAgent(agent=agent, session_store=store)
        result = conversation.run(payload.question, session_id=session_id)
        elapsed_ms = (perf_counter() - started) * 1000
    except Exception as exc:
        elapsed_ms = (perf_counter() - started) * 1000
        try:
            save_error_trace(
                session_id=session_id, user=user, question=payload.question,
                error=exc, elapsed_ms=elapsed_ms,
            )
        except Exception:
            # A second storage failure must not replace the readable API error.
            pass
        # Do not expose upstream SDK details, prompts, local paths or credentials.
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Agent 暂时无法完成本次回答，请检查模型服务配置或稍后重试。",
        ) from None

    trace_id = None
    trace_saved = False
    warning = None
    try:
        trace_id = save_success_trace(
            session_id=session_id, user=user, question=payload.question,
            result=result, elapsed_ms=elapsed_ms,
        )
        trace_saved = trace_id is not None
        if not trace_saved:
            warning = "回答已生成并保存，但本轮 Trace 写入失败。"
    except Exception:
        # The answer and messages have already been committed by the session store.
        warning = "回答已生成并保存，但本轮 Trace 写入失败。"
    message_id = None
    try:
        # Persist citations even if Trace insertion failed. The message can still
        # display its textbook sources; citation_status is restored from Trace
        # whenever the Trace row exists.
        store.attach_trace(session_id, trace_id, result.citations)
        message_id = store.last_assistant_message_id
    except Exception:
        warning = "回答已保存，但引用信息或 Trace 关联写入失败。"

    return {
        "session_id": session_id,
        "message_id": message_id,
        "trace_id": trace_id,
        "answer": result.answer,
        "status": result.status,
        "citation_status": result.citation_status,
        "citations": result.citations,
        "tool_trace": result.tool_trace,
        "usage": result.usage,
        "history_turns": result.history_turns,
        "elapsed_ms": int(elapsed_ms),
        "trace_saved": trace_saved,
        "warning": warning,
    }


@router.delete("/{session_id}/messages", summary="清空会话消息但保留会话")
def clear_messages(session_id: str, user: dict = Depends(require_student)):
    if not clear_session_messages(session_id, user["id"]):
        raise HTTPException(status_code=404, detail="会话不存在。")
    return {"ok": True, "session_id": session_id}


@router.delete("/{session_id}", summary="删除会话")
def remove_session(session_id: str, user: dict = Depends(require_student)):
    if not delete_session(session_id, user["id"]):
        raise HTTPException(status_code=404, detail="会话不存在。")
    return {"ok": True, "session_id": session_id}
