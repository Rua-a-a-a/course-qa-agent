from fastapi import HTTPException, Request


def require_idle_operation(request: Request):
    lock = request.app.state.model_operation_lock
    if not lock.acquire(blocking=False):
        raise HTTPException(409, "当前有评测、问答或知识库操作正在运行，请稍后重试。")
    try:
        yield
    finally:
        lock.release()
