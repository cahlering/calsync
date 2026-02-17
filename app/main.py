"""FastAPI application entry point."""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.config import settings
from app.database import init_db
from app.routers import auth, calendars, events, export, sync, web

# Configure logging
logging.basicConfig(
    level=getattr(logging, settings.log_level.upper()),
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan handler for startup/shutdown events."""
    from app.services import scheduler

    # Startup
    logger.info(f"Starting {settings.app_name}")
    init_db()
    settings.upload_dir.mkdir(parents=True, exist_ok=True)

    # Optionally start background scheduler
    if settings.auto_start_scheduler:
        scheduler.start_scheduler(settings.sync_interval_minutes)
        logger.info(f"Background sync started (every {settings.sync_interval_minutes} min)")

    yield

    # Shutdown
    scheduler.stop_scheduler()
    logger.info("Application shutdown complete")


app = FastAPI(
    title=settings.app_name,
    description="Calendar synchronization application",
    version="0.1.0",
    lifespan=lifespan,
)

# Templates setup
templates = Jinja2Templates(directory="app/templates")

# Include routers
app.include_router(web.router)  # Web UI routes
app.include_router(auth.router)  # OAuth routes
app.include_router(calendars.router, prefix="/api")
app.include_router(events.router, prefix="/api")
app.include_router(sync.router, prefix="/api")  # Sync and conflict detection
app.include_router(export.router, prefix="/api")  # ICS export


@app.get("/health")
async def health():
    """Health check endpoint."""
    return {"status": "healthy"}
