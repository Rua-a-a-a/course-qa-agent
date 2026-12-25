"""FastAPI entry point for the course web application."""
from __future__ import annotations

import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from app.api.safe_errors import safe_validation_error, safe_api_errors
from fastapi.middleware.cors import CORSMiddleware

from app.api.routers.health import router as health_router
from app.api.routers.auth import router as auth_router
from app.api.routers.sessions import router as sessions_router
from app.api.routers.admin import router as admin_router
from app.api.routers.documents import router as documents_router
from app.api.routers.evaluations import router as evaluations_router
from app.api.evaluation_manager import EvaluationManager
from app.api.routers.quality import router as quality_router
from app.api.routers.regressions import router as regressions_router
from app.api.routers.accounts import router as accounts_router


def create_app(*, agent_factory=None, evaluation_factory=None, evaluation_root=None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        agent = app.state.react_agent
        if agent is not None:
            close = getattr(agent, "close", None)
            if callable(close):
                close()

    app = FastAPI(
        title="课程知识库问答 Agent API",
        description="Web 后端：用户认证、会话持久化、Agent 问答与 Trace 管理。",
        version="0.2.0",
        lifespan=lifespan,
    )
    app.state.agent_factory = agent_factory
    app.state.react_agent = None
    app.state.agent_lock = threading.Lock()
    app.state.model_operation_lock = threading.Lock()
    evaluation_options = {"operation_lock": app.state.model_operation_lock,
                          "conversation_factory": evaluation_factory}
    if evaluation_root is not None:
        evaluation_options["root"] = evaluation_root
    app.state.evaluation_manager = EvaluationManager(**evaluation_options)
    app.add_exception_handler(RequestValidationError, safe_validation_error)
    app.middleware("http")(safe_api_errors)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )
    app.include_router(health_router, prefix="/api")
    app.include_router(auth_router, prefix="/api")
    app.include_router(sessions_router, prefix="/api")
    app.include_router(admin_router, prefix="/api")
    app.include_router(documents_router, prefix="/api")
    app.include_router(evaluations_router, prefix="/api")
    app.include_router(quality_router, prefix="/api")
    app.include_router(regressions_router, prefix="/api")
    app.include_router(accounts_router, prefix="/api")
    return app


app = create_app()
