import sys
from pathlib import Path
from contextlib import asynccontextmanager

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles

from backend.app.database import init_db
from backend.app.config import CORS_ORIGINS, SCHEDULER_ENABLED
from backend.app.security import RateLimitMiddleware, SecurityHeadersMiddleware
from backend.app.services.scheduler_service import SchedulerService
from backend.app.api.router import router

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: Initialize Database and Start scheduler
    init_db()
    if SCHEDULER_ENABLED:
        SchedulerService.start()
    yield
    # Shutdown
    SchedulerService.stop()

app = FastAPI(
    title="Agentic AI Financial Intelligence & Data Management Platform",
    description="FinIntel: data management, market intelligence, knowledge/RAG, multi-agent system, impact assessment, predictive analytics, scenarios, recommendations, explainability, multilingual chat.",
    version="1.0.0",
    lifespan=lifespan
)

# Security headers & rate limiting middleware (outermost runs first on request)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(RateLimitMiddleware)

# Compress large JSON responses (orchestration dossiers, reports).
app.add_middleware(GZipMiddleware, minimum_size=1024)

# CORS: explicit origins from configuration, never a wildcard with
# credentials. Set FININTEL_CORS_ORIGINS for deployed frontends.
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-API-Key"],
)

# Include API Router
app.include_router(router)

# Mount Frontend static files (Prioritize React Claymorphic SPA Build)
REACT_DIST_DIR = Path(__file__).resolve().parent.parent.parent / "frontend-react" / "dist"
VANILLA_FRONTEND_DIR = Path(__file__).resolve().parent.parent.parent / "frontend"

if REACT_DIST_DIR.exists():
    app.mount("/", StaticFiles(directory=str(REACT_DIST_DIR), html=True), name="frontend-react")
elif VANILLA_FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(VANILLA_FRONTEND_DIR), html=True), name="frontend")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("backend.app.main:app", host="127.0.0.1", port=8000, reload=True)
