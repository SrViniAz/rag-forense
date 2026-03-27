"""RAG Forense v2.1 — Aplicação Principal com Multi-Agentes"""
import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
import os

from .config import get_settings
from .routers.routes import (
    query_router, documents_router, meetings_router,
    benchmark_router, reports_router, audit_router, metrics_router,
    cache_router,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)
settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("🚀 RAG Forense v2.1 iniciando — Multi-Agente + Cache Semântico")
    try:
        from .services.search_service import SearchService
        from .services.audit_service import AuditService
        s = SearchService()
        a = AuditService()
        await s.ensure_indexes_exist()
        await a.ensure_containers()
        logger.info("✅ 5 índices AI Search + Cosmos DB inicializados")
    except Exception as e:
        logger.warning(f"⚠️  Serviços não configurados: {e}")
    yield
    logger.info("RAG Forense v2.1 encerrando...")


app = FastAPI(
    title="RAG Forense v2.1 — Multi-Agente",
    description=(
        "Sistema RAG Governado com 4 agentes especialistas (Jurídico, Financeiro, "
        "Compliance, Saúde) + Orquestrador + Validador. "
        "Streaming SSE · Cache Semântico · Agent Timeline · Análise Proativa · "
        "Benchmark ao vivo · Relatório PDF · Validação de Reuniões · "
        "Key Vault + Managed Identity."
    ),
    version=settings.APP_VERSION,
    lifespan=lifespan,
    docs_url="/api/docs",
    redoc_url="/api/redoc",
)

app.add_middleware(
    CORSMiddleware, allow_origins=["*"],
    allow_credentials=True, allow_methods=["*"], allow_headers=["*"],
)

PREFIX = "/api/v1"
app.include_router(query_router,     prefix=PREFIX)
app.include_router(documents_router, prefix=PREFIX)
app.include_router(meetings_router,  prefix=PREFIX)
app.include_router(benchmark_router, prefix=PREFIX)
app.include_router(reports_router,   prefix=PREFIX)
app.include_router(audit_router,     prefix=PREFIX)
app.include_router(metrics_router,   prefix=PREFIX)
app.include_router(cache_router,     prefix=PREFIX)   # novo v2.1

frontend_path = os.path.join(os.path.dirname(__file__), "..", "..", "frontend")
if os.path.exists(frontend_path):
    app.mount("/static", StaticFiles(directory=os.path.join(frontend_path, "static")), name="static")

    @app.get("/", include_in_schema=False)
    async def root():
        return FileResponse(os.path.join(frontend_path, "index.html"))

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str):
        return FileResponse(os.path.join(frontend_path, "index.html"))
