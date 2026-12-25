from fastapi import APIRouter

from app.database import get_database_status

router = APIRouter(tags=["system"])


@router.get("/health", summary="服务健康检查")
def health_check() -> dict:
    """Check API availability and the configured SQLite schema without loading the Agent."""
    database = get_database_status()
    return {
        "status": "ok" if database["status"] == "ready" else "degraded",
        "service": "course-qa-agent-api",
        "database": database,
    }
