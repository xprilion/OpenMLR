"""FastAPI application — OpenMLR backend entry point."""

import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .config import load_config
from .db.engine import engine
from .db.models import Base
from .services.event_bus import EventBus
from .services.session_manager import SessionManager

FRONTEND_DIST = Path(__file__).parent.parent.parent / "frontend" / "dist"


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup: create tables & shared state. Shutdown: teardown sessions."""
    import asyncio
    import logging

    logger = logging.getLogger("openmlr.app")

    # Retry creating tables in case DB is initializing on container launch
    for attempt in range(1, 6):
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            logger.info("Database tables created successfully")
            break
        except Exception as e:
            logger.warning(
                "Database initialization attempt %d/5 failed: %s",
                attempt,
                e,
            )
            if attempt < 5:
                await asyncio.sleep(2)
            else:
                logger.error("Proceeding without verified database connection: %s", e)

    config = load_config()
    event_bus = EventBus()
    session_manager = SessionManager(event_bus=event_bus, default_config=config)

    app.state.config = config
    app.state.event_bus = event_bus
    app.state.session_manager = session_manager

    # Start Redis event bridge for cross-worker communication (background jobs)
    try:
        await event_bus.start_redis_bridge()
        logger.info("Redis event bridge started")
    except Exception as e:
        logger.warning("Failed to start Redis event bridge: %s", e)

    yield

    # Cleanup
    try:
        await event_bus.stop_redis_bridge()
    except Exception:
        pass
    for conv_id in list(session_manager.sessions.keys()):
        try:
            await session_manager.remove_session(conv_id)
        except Exception:
            pass
    try:
        await engine.dispose()
    except Exception:
        pass


_DEV_MODE = os.environ.get("DEV_MODE", "").lower() in ("1", "true", "yes")

app = FastAPI(
    title="OpenMLR",
    description="ML research intern — reads papers, trains models, writes papers",
    version=__version__,
    lifespan=lifespan,
    docs_url="/docs" if _DEV_MODE else None,
    redoc_url="/redoc" if _DEV_MODE else None,
)

# CORS configuration
# In dev mode, allow the Vite dev server origin explicitly.
# In production, restrict to the same origin (frontend served from same port).
_default_cors = "http://localhost:3000,http://localhost:5173"
_cors_origins = os.environ.get("CORS_ORIGINS", _default_cors).split(",")
_cors_origins = [origin.strip() for origin in _cors_origins if origin.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
    expose_headers=["Content-Type"],
)

# ── API routers ──────────────────────────────────────────
from .auth.router import router as auth_router
from .routes.ablation import router as ablation_router
from .routes.agent import router as agent_router
from .routes.compute import router as compute_router
from .routes.datasets import router as datasets_router
from .routes.eval import router as eval_router
from .routes.experiments import router as experiments_router
from .routes.figures import router as figures_router
from .routes.health import router as health_router
from .routes.keys import router as keys_router
from .routes.mcp import router as mcp_router
from .routes.models import router as models_router
from .routes.projects import router as projects_router
from .routes.reproducibility import router as reproducibility_router
from .routes.research import router as research_router
from .routes.review import router as review_router
from .routes.settings import router as settings_router
from .routes.sweeps import router as sweeps_router
from .routes.terminal import router as terminal_router
from .routes.writing import router as writing_router

app.include_router(auth_router)
app.include_router(agent_router)
app.include_router(settings_router)
app.include_router(health_router)
app.include_router(keys_router)
app.include_router(compute_router)
app.include_router(mcp_router)
app.include_router(projects_router)
app.include_router(research_router)
app.include_router(review_router)
app.include_router(eval_router)
app.include_router(experiments_router)
app.include_router(datasets_router)
app.include_router(sweeps_router)
app.include_router(models_router)
app.include_router(figures_router)
app.include_router(reproducibility_router)
app.include_router(ablation_router)
app.include_router(terminal_router)
app.include_router(writing_router)


# ── Global error handler ────────────────────────────────
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    import logging

    logger = logging.getLogger(__name__)
    logger.exception(f"Unhandled exception: {exc}")
    # Don't leak internal details to client
    return JSONResponse(
        status_code=500,
        content={"error": "Internal server error"},
    )


# ── Static frontend serving / Dev mode Swagger ──────────
if _DEV_MODE:
    # In dev mode: no static frontend — Vite dev server on :5173 handles the UI.
    # Redirect root to Swagger docs so :3000 is useful for API exploration.
    from fastapi.responses import RedirectResponse

    @app.get("/", include_in_schema=False)
    async def root_redirect():
        return RedirectResponse(url="/docs")
else:
    # Production: serve the built frontend SPA from frontend/dist.
    if FRONTEND_DIST.is_dir() and (FRONTEND_DIST / "index.html").exists():
        # Serve hashed asset bundles
        if (FRONTEND_DIST / "assets").is_dir():
            app.mount(
                "/assets",
                StaticFiles(directory=str(FRONTEND_DIST / "assets")),
                name="assets",
            )

        @app.get("/{full_path:path}")
        async def serve_frontend(full_path: str):
            """SPA fallback — serve index.html for all non-API routes."""
            if full_path.startswith("api/"):
                return JSONResponse(status_code=404, content={"error": "Not found"})

            file_path = FRONTEND_DIST / full_path
            if file_path.is_file() and file_path.suffix:
                return FileResponse(str(file_path))

            return FileResponse(str(FRONTEND_DIST / "index.html"))
    else:
        @app.get("/")
        async def root_status():
            """Root endpoint fallback when static assets are not served."""
            return JSONResponse(
                content={"status": "ok", "app": "OpenMLR", "version": __version__}
            )
