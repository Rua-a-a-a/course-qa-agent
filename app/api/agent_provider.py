"""Lazily create one reusable ReActAgent per FastAPI process."""
from __future__ import annotations

import threading
from fastapi import Request


def get_react_agent(request: Request):
    app = request.app
    if app.state.react_agent is not None:
        return app.state.react_agent
    with app.state.agent_lock:
        if app.state.react_agent is None:
            factory = app.state.agent_factory
            if factory is None:
                from app.agent.runner import ReActAgent
                factory = ReActAgent
            app.state.react_agent = factory()
    return app.state.react_agent
