import sys
from pathlib import Path
from contextlib import asynccontextmanager

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from backend.app.database import init_db
from backend.app.config import SCHEDULER_ENABLED
from backend.app.services.scheduler_service import SchedulerService
from backend.app.api.router import router

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: Initialize Database and Start FR-004 Scheduler
    init_db()
    if SCHEDULER_ENABLED:
        SchedulerService.start()
    yield
    # Shutdown
    SchedulerService.stop()

app = FastAPI(
    title="Agentic AI Financial Intelligence & Data Management Platform",
    description="FinIntel: FR-001–FR-004 data management, FR-005–FR-009 market intelligence, FR-010–FR-014 knowledge/RAG, FR-015–FR-023 multi-agent system, FR-024–FR-027 impact assessment, FR-028–FR-033 predictive analytics, FR-034–FR-036 scenarios, FR-037–FR-040 recommendations, FR-041–FR-044 explainability, FR-045–FR-047 multilingual chat.",
    version="1.0.0",
    lifespan=lifespan
)

# CORS Configuration
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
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
