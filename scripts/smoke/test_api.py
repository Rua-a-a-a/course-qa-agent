"""Smoke test for the FastAPI bootstrap.

Start the API first:
    python -m uvicorn app.api.main:app --host 127.0.0.1 --port 8000
Then run:
    python -m scripts.smoke.test_api
"""
from __future__ import annotations

import json
from urllib.error import URLError
from urllib.request import urlopen

URL = "http://127.0.0.1:8000/api/health"


def main() -> int:
    try:
        with urlopen(URL, timeout=5) as response:
            payload = json.loads(response.read().decode("utf-8"))
            if response.status != 200 or payload.get("service") != "course-qa-agent-api":
                raise RuntimeError("Health response did not match the expected schema.")
            database = payload.get("database", {})
            print("API: PASS")
            print(f"Database status: {database.get('status', 'unknown')}")
            if database.get("status") == "ready":
                print("SQLite V1.1: PASS")
            else:
                print("SQLite V1.1: NOT READY (API is reachable; configure the database before 5.2)")
            return 0
    except (URLError, TimeoutError, json.JSONDecodeError, RuntimeError) as exc:
        print(f"API: FAIL ({type(exc).__name__})")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
