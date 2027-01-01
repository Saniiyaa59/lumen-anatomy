from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware

from app.access import check_settings, gate
from app.config import settings
from app.learners import router as learners_router
from app.registry import get_registry
from app.schemas import CommandRequest, CommandResponse
from app.sessions import router as sessions_router
from app.site import Site
from app.speech import router as speech_router
from app.stub import stub_response

check_settings()
app = FastAPI(title="Lumen API")
app.include_router(sessions_router)
app.include_router(learners_router)
app.include_router(speech_router)

# The last one added is the first to see a request, so CORS headers are on the gate's refusals too.
app.middleware("http")(gate)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_origin],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/tutor")
def tutor() -> dict[str, str]:
    """Where study sessions come from, so the app can tell the student what to expect."""
    return {"source": settings.session_source}


@app.post("/api/command")
def command(request: CommandRequest) -> CommandResponse:
    """Handle one student command. Currently a stub that returns sample responses."""
    registry = get_registry()
    clicked = [*request.selection, *(click.structure_id for click in request.click_events)]
    unknown = sorted({structure_id for structure_id in clicked if structure_id not in registry})
    if unknown:
        raise HTTPException(status_code=422, detail=f"unknown structure ids: {unknown}")
    return stub_response(request)


# Last, so that it only gets the paths no route above has taken.
if settings.site_dir:
    app.add_middleware(GZipMiddleware, compresslevel=5)
    app.mount("/", Site(directory=settings.site_dir, html=True), name="site")
