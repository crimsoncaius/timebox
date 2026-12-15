"""Start from backend with python -m scripts.playground."""

from pathlib import Path
from threading import Lock

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .runtime import PAGES, Experiment, get_settings, run

app = FastAPI(openapi_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
directory = Path(__file__).parent
lock = Lock()
settings = get_settings()
config = dict(
    pages=PAGES,
    router=bool(settings.subq_api_key),
    provider="OpenAI" if settings.openai_api_key else "OpenRouter" if settings.openrouter_api_key else None,
    model=settings.openai_assistant_model if settings.openai_api_key else settings.assistant_chat_model,
)


@app.middleware("http")
async def local_only(request: Request, call_next):
    if request.method == "POST" and (
        request.headers.get("origin") != f"http://{request.headers['host']}"
        or request.headers.get("content-type") != "application/json"
    ):
        return JSONResponse({"detail": "Use the local playground."}, status_code=403)
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'"
    )
    return response


@app.get("/config")
def configuration():
    return config


@app.get("/")
@app.get("/{asset}")
def index(asset: str = "index.html"):
    if asset not in {"index.html", "style.css", "play.js"}:
        raise HTTPException(404)
    return FileResponse(directory / asset)


@app.post("/run")
def execute(spec: Experiment):
    # isolated_client temporarily replaces process-wide database bindings.
    with lock:
        try:
            return run(spec)
        except SQLAlchemyError:
            raise HTTPException(400, "Check DATABASE_URL, account access and planner schema.") from None
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        except Exception as exc:
            raise HTTPException(500, f"Experiment failed ({type(exc).__name__}).") from None


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8765)
