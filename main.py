"""Main FastAPI entry point (like server.js / app.js in MERN)."""

from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.database import close_db, init_db
from app.modules.auth.router import router as auth_router
from app.modules.bookings.router import router as bookings_router
from app.modules.events.router import router as events_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: connect to MongoDB (warns cleanly if MONGO_URL isn't set yet)
    init_db()
    yield
    # Shutdown: close MongoDB client
    close_db()


app = FastAPI(
    title="event-cactro API",
    description="Modular monolith backend for Event Management (FastAPI + MongoDB + JWT)",
    version="0.1.0",
    lifespan=lifespan,
)

# Allow frontend / browser requests during development (like app.use(cors()))
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Register feature module routers (like app.use('/api/auth', authRoutes))
app.include_router(auth_router)
app.include_router(events_router)
app.include_router(bookings_router)


@app.get("/", tags=["Health"])
def read_root():
    return {"status": "ok", "service": "event-cactro"}


@app.get("/health", tags=["Health"])
def health_check():
    return {"status": "healthy"}
