"""
Routers — RAG Forense v2.1
query · query/stream (SSE) · documents · meetings · benchmark · audit · metrics · reports · cache

Melhorias v2.1:
- POST /query/stream: endpoint SSE que transmite eventos de progresso ao vivo
  (safety → routing → agent_start → agent_complete → validation → done)
- DELETE /cache/clear: invalida o cache semântico após reindexação
- Restante inalterado em relação à v2
"""
import asyncio, json, uuid, time
from datetime import datetime, timezone
from fastapi import APIRouter, UploadFile, File, Form, HTTPException, Request
from fastapi.responses import StreamingResponse, JSONResponse
from ..agents.orchestrator import AgenteOrquestrador
from ..services.audit_service import AuditService
from ..services.document_service import DocumentService
from ..services.pdf_service import generate_forensic_pdf
from ..services.proactive_service import ProactiveAnalysisService
from ..services.search_service import SearchService, ALL_INDEXES
from ..services.cache_service import SemanticCacheService
from ..models.schemas import (
    QueryRequest, QueryResponse, MeetingValidationRequest,
    MeetingValidationResponse, BenchmarkRequest, BenchmarkResponse,
    DocumentUploadResponse, DocumentType, AgentType,
)
from ..config import get_settings
import logging

logger = logging.getLogger(__name__)
settings = get_settings()

orchestrator = AgenteOrquestrador()
audit = AuditService()
doc_svc = DocumentService()
proactive_svc = ProactiveAnalysisService()
search_svc = SearchService()
cache_svc = SemanticCacheService()

AGENT_INDEX_MAP = {
    AgentType.JURIDICO:   settings.AZURE_SEARCH_INDEX_JURIDICO,
    AgentType.FINANCEIRO: settings.AZURE_SEARCH_INDEX_FINANCEIRO,
    AgentType.COMPLIANCE: settings.AZURE_SEARCH_INDEX_COMPLIANCE,
    AgentType.SAUDE:      settings.AZURE_SEARCH_INDEX_SAUDE,
}

DOC_TYPE_AGENT = {
    DocumentType.CONTRACT:      AgentType.JURIDICO,
    DocumentType.POLICY:        AgentType.COMPLIANCE,
    DocumentType.SOP:           AgentType.JURIDICO,
    DocumentType.NORM:          AgentType.COMPLIANCE,
    DocumentType.JURISPRUDENCE: AgentType.JURIDICO,
    DocumentType.FINANCIAL:     AgentType.FINANCEIRO,
}


# ══════════════════════════════════════════════════════════════════════════════
# QUERY ROUTER
# ══════════════════════════════════════════════════════════════════════════════
query_router = APIRouter(prefix="/query", tags=["query"])


@query_router.post("", response_model=QueryResponse)
async def forensic_query(request: QueryRequest):
    """Pipeline RAG Forense multi-agente completo."""
    try:
        response = await orchestrator.process(request)
        asyncio.create_task(audit.log_query(response))
        asyncio.create_task(audit.log_metrics(response))
        asyncio.create_task(audit.log_timeline(response.query_id, response))
        return response
    except Exception as e:
        raise HTTPException(500, f"Erro no pipeline: {str(e)}")


@query_router.post("/stream")
async def forensic_query_stream(request: QueryRequest):
    """
    Pipeline RAG Forense com streaming SSE.

    Transmite eventos JSON em tempo real enquanto os agentes processam:
      {"event":"start",       "data": {...}}
      {"event":"cache_hit",   "data": {"query_id": "..."}}
      {"event":"routing",     "data": {"agents": [...]}}
      {"event":"agent_start", "data": {"agent": "AGENT-JUR"}}
      {"event":"agent_done",  "data": {"agent": "AGENT-JUR", "fragments": 8, "ms": 4200}}
      {"event":"validating",  "data": {}}
      {"event":"done",        "data": <QueryResponse completo>}
      {"event":"error",       "data": {"message": "..."}}

    O frontend conecta via EventSource e atualiza o Agent Timeline ao vivo.
    """
    async def generate():
        query_id = str(uuid.uuid4())
        start_ms = time.time()

        def sse(event: str, data: dict) -> str:
            return f"data: {json.dumps({'event': event, 'data': data}, default=str, ensure_ascii=False)}\n\n"

        try:
            # ── Evento de início ─────────────────────────────────────────────
            yield sse("start", {"query_id": query_id, "query": request.query[:120]})

            # ── Safety check ─────────────────────────────────────────────────
            from ..services.safety_service import ContentSafetyService
            safety_svc = ContentSafetyService()
            safety_in = await safety_svc.check_text(request.query)
            if not safety_in.is_safe:
                yield sse("error", {"message": safety_in.message or "Bloqueado pela política de segurança."})
                return

            # ── Cache check ───────────────────────────────────────────────────
            if settings.SEMANTIC_CACHE_ENABLED:
                cached = await cache_svc.get(request.query)
                if cached:
                    cached["query_id"] = query_id
                    cached["processing_time_ms"] = int((time.time() - start_ms) * 1000)
                    yield sse("cache_hit", {"query_id": query_id})
                    yield sse("done", cached)
                    return

            # ── Roteamento ────────────────────────────────────────────────────
            active_agents = await orchestrator._route(request.query, request.active_agents)
            yield sse("routing", {"agents": [a.value for a in active_agents]})

            # ── Execução dos agentes com progresso ao vivo ────────────────────
            agent_map = {
                AgentType.JURIDICO:    orchestrator.jur,
                AgentType.FINANCEIRO:  orchestrator.fin,
                AgentType.COMPLIANCE:  orchestrator.com,
                AgentType.SAUDE:       orchestrator.sau,
            }

            # Calcula offsets globais
            agent_offsets = {}
            offset = 0
            for agent in active_agents:
                agent_offsets[agent] = offset
                offset += settings.MAX_CHUNKS_PER_QUERY

            # Emite agent_start para cada agente ativado
            for agent in active_agents:
                if agent in agent_map:
                    yield sse("agent_start", {"agent": agent.value})

            # Executa em paralelo (mesma lógica do orchestrator.process)
            tasks = {
                agent: agent_map[agent].run(
                    request.query, request.document_ids,
                    global_offset=agent_offsets[agent]
                )
                for agent in active_agents if agent in agent_map
            }

            t_agents = time.time()
            outputs = await asyncio.gather(*list(tasks.values()), return_exceptions=True)
            results_map = {}
            for agent, output in zip(list(tasks.keys()), outputs):
                if isinstance(output, Exception):
                    logger.error(f"Agente {agent} falhou no stream: {output}")
                    results_map[agent] = ("", [], [])
                    yield sse("agent_done", {
                        "agent": agent.value, "fragments": 0,
                        "ms": int((time.time() - t_agents) * 1000), "error": True
                    })
                else:
                    results_map[agent] = output
                    _, search_results, _ = output
                    yield sse("agent_done", {
                        "agent": agent.value,
                        "fragments": len(search_results),
                        "ms": int((time.time() - t_agents) * 1000),
                    })

            # ── Consolida fragmentos ──────────────────────────────────────────
            from ..models.schemas import SourceFragment, ViolationFound
            all_fragments = []
            agent_answers = {}
            chunks_retrieved = 0

            for agent, (answer, search_results, _) in results_map.items():
                if answer:
                    agent_answers[agent] = answer
                    frags = agent_map[agent].build_fragments(
                        search_results, global_offset=agent_offsets[agent]
                    )
                    all_fragments.extend(frags)
                    chunks_retrieved += len(search_results)

            # Violações em paralelo
            violation_tasks = [
                agent_map[agent].extract_violations(
                    answer, search_results,
                    global_offset=agent_offsets[agent]
                )
                for agent, (answer, search_results, _) in results_map.items()
                if answer
            ]
            raw_viol = await asyncio.gather(*violation_tasks, return_exceptions=True)
            all_violations = []
            seen_clauses: set = set()
            for result in raw_viol:
                if isinstance(result, list):
                    for v in result:
                        key = (v.clause_reference, v.violation_description[:80])
                        if key not in seen_clauses:
                            seen_clauses.add(key)
                            all_violations.append(v)

            if not agent_answers:
                yield sse("error", {"message": "Não encontrei documentos relevantes na base para esta consulta."})
                return

            # ── Validação ─────────────────────────────────────────────────────
            yield sse("validating", {"fragments": len(all_fragments), "violations": len(all_violations)})

            val_result = await orchestrator.val.validate_and_synthesize(
                query=request.query,
                agent_answers=agent_answers,
                all_fragments=all_fragments,
                all_violations=all_violations,
            )

            safety_out = await safety_svc.check_response(val_result["answer"])

            # ── Resposta final ────────────────────────────────────────────────
            from ..models.schemas import RAGMetrics, RiskLevel, SafetyResult
            elapsed = int((time.time() - start_ms) * 1000)
            h = val_result["hallucination"]
            confidence = val_result["confidence"]

            metrics = RAGMetrics(
                confidence_score=confidence,
                faithfulness_score=h.get("faithfulness_score", 0.8),
                context_relevance_score=h.get("context_relevance_score", 0.8),
                answer_relevance_score=h.get("answer_relevance_score", 0.8),
                hallucination_risk=RiskLevel(h.get("hallucination_risk", "low")),
                chunks_retrieved=chunks_retrieved,
                chunks_used=min(chunks_retrieved, settings.MAX_CHUNKS_PER_QUERY * len(active_agents)),
                latency_ms=elapsed,
                agents_activated=active_agents,
            )

            # Constrói agent_timeline a partir dos outputs
            from ..models.schemas import AgentEvent
            timeline = []
            for agent, (_, _, agent_tl) in results_map.items():
                timeline.extend(agent_tl)

            response = QueryResponse(
                query_id=query_id,
                query=request.query,
                answer=val_result["answer"],
                violations_found=sorted(all_violations, key=lambda v: {"high": 0, "medium": 1, "low": 2}.get(v.severity, 3)),
                conflicts_found=val_result["conflicts"],
                source_fragments=sorted(all_fragments, key=lambda f: f.relevance_score, reverse=True)[:12],
                agent_timeline=timeline,
                metrics=metrics,
                safety_input=safety_in,
                safety_output=safety_out,
                timestamp=datetime.now(timezone.utc),
                processing_time_ms=elapsed,
            )

            # Grava no cache e auditoria em background
            asyncio.create_task(audit.log_query(response))
            asyncio.create_task(audit.log_metrics(response))
            if settings.SEMANTIC_CACHE_ENABLED:
                asyncio.create_task(cache_svc.set(request.query, response.model_dump(mode="json")))

            yield sse("done", response.model_dump(mode="json"))

        except Exception as e:
            logger.error(f"SSE stream error: {e}", exc_info=True)
            yield sse("error", {"message": str(e)})

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",   # desativa buffer do nginx
            "Connection": "keep-alive",
        },
    )


# ══════════════════════════════════════════════════════════════════════════════
# CACHE ROUTER
# ══════════════════════════════════════════════════════════════════════════════
cache_router = APIRouter(prefix="/cache", tags=["cache"])


@cache_router.delete("/clear")
async def clear_semantic_cache():
    """Invalida todo o cache semântico. Executar após reindexação de documentos."""
    deleted = await cache_svc.invalidate_all()
    return {"deleted": deleted, "container": settings.AZURE_COSMOS_CONTAINER_CACHE}


# ══════════════════════════════════════════════════════════════════════════════
# DOCUMENTS ROUTER  (inalterado da v2)
# ══════════════════════════════════════════════════════════════════════════════
documents_router = APIRouter(prefix="/documents", tags=["documents"])


@documents_router.get("")
async def list_documents():
    return await audit.list_document_registry()


@documents_router.post("/upload", response_model=DocumentUploadResponse)
async def upload_document(
    file: UploadFile = File(...),
    document_type: DocumentType = Form(DocumentType.POLICY),
    document_name: str = Form(None),
    is_reference: str = Form("true"),
    supplier_name: str = Form(""),
):
    if not file.filename:
        raise HTTPException(400, "Nome do arquivo obrigatório.")
    ext = file.filename.rsplit(".", 1)[-1].lower()
    if ext not in ["pdf", "txt"]:
        raise HTTPException(400, "Somente PDF e TXT são aceitos.")

    content = await file.read()
    if len(content) / (1024*1024) > settings.MAX_UPLOAD_SIZE_MB:
        raise HTTPException(400, f"Arquivo excede {settings.MAX_UPLOAD_SIZE_MB}MB.")

    document_id = str(uuid.uuid4())
    display_name = document_name or file.filename

    try:
        is_ref = is_reference.lower() == "true"
        if is_ref:
            agent = DOC_TYPE_AGENT.get(document_type, AgentType.JURIDICO)
            index_name = AGENT_INDEX_MAP[agent]
        else:
            index_name = settings.AZURE_SEARCH_INDEX_CONTRATOS_EXTERNOS
            agent = AgentType.JURIDICO

        await search_svc.ensure_indexes_exist()
        chunks, pages = await doc_svc.extract_and_chunk(content, document_id, display_name, document_type.value)

        if not chunks:
            raise HTTPException(422, "Não foi possível extrair texto do documento.")

        await search_svc.index_chunks(chunks, index_name)

        alert_id = None
        if settings.PROACTIVE_ANALYSIS_ENABLED:
            _doc_id = document_id
            _doc_name = display_name
            _doc_type = document_type.value

            async def run_proactive():
                try:
                    alert = await proactive_svc.analyze_document(_doc_id, _doc_name, _doc_type)
                    logger.info(f"[PROATIVO] {_doc_name} — {alert.violations_count} violações")
                except Exception as e:
                    logger.warning(f"[PROATIVO] falhou: {e}")

            asyncio.create_task(run_proactive())

        await audit.register_document(
            document_id=document_id, document_name=display_name,
            document_type=document_type.value, pages=pages,
            chunks=len(chunks), index_name=index_name,
            is_reference=is_ref,
            supplier_name=supplier_name if not is_ref else None,
        )

        # Invalida cache após novo documento indexado
        if settings.SEMANTIC_CACHE_ENABLED:
            asyncio.create_task(cache_svc.invalidate_all())

        return DocumentUploadResponse(
            document_id=document_id, document_name=display_name,
            document_type=document_type, pages_extracted=pages,
            chunks_created=len(chunks), status="indexed",
            timestamp=datetime.now(timezone.utc),
            proactive_alert_id=alert_id,
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(500, f"Erro no processamento: {str(e)}")


@documents_router.delete("/{document_id}")
async def delete_document(document_id: str, document_type: str = "policy", is_reference: str = "true"):
    try:
        is_ref = is_reference.lower() == "true"
        if is_ref:
            dt = DocumentType(document_type) if document_type in [e.value for e in DocumentType] else DocumentType.POLICY
            agent = DOC_TYPE_AGENT.get(dt, AgentType.JURIDICO)
            index_name = AGENT_INDEX_MAP[agent]
        else:
            index_name = settings.AZURE_SEARCH_INDEX_CONTRATOS_EXTERNOS

        await search_svc.delete_document(document_id, index_name)
        await audit.delete_document_registry(document_id)
        if settings.SEMANTIC_CACHE_ENABLED:
            asyncio.create_task(cache_svc.invalidate_all())
        return {"status": "deleted", "document_id": document_id}
    except Exception as e:
        raise HTTPException(500, f"Erro ao deletar: {str(e)}")


# ══════════════════════════════════════════════════════════════════════════════
# MEETINGS ROUTER  (inalterado da v2)
# ══════════════════════════════════════════════════════════════════════════════
meetings_router = APIRouter(prefix="/meetings", tags=["meetings"])


@meetings_router.post("/pdf")
async def generate_meeting_pdf_report(request: MeetingValidationRequest):
    """Gera PDF do relatório de conformidade de reunião."""
    from ..services.pdf_service import generate_meeting_pdf as gen_pdf
    # Reutiliza a validação e gera o PDF do resultado
    orc_req = QueryRequest(
        query=(
            f"Analise a conformidade desta reunião:\n"
            f"Título: {request.meeting_title or 'Sem título'}\n"
            f"Data: {request.meeting_date or 'Não informada'}\n\n"
            f"Transcrição:\n{request.transcript[:3000]}"
        )
    )
    from ..agents.orchestrator import AgenteOrquestrador as Orc
    orc = Orc()
    resp = await orc.process(orc_req)

    decisions = []
    for v in resp.violations_found:
        decisions.append({
            "decision": v.clause_reference,
            "compliance_status": v.severity,
            "issues": [v.violation_description],
            "recommendations": [v.recommendation or ""],
        })
    overall = (
        "✅ CONFORME — Reunião dentro das políticas"
        if not resp.violations_found else (
            "🔴 NÃO CONFORME — Violações críticas identificadas"
            if any(v.severity == "high" for v in resp.violations_found)
            else "⚠️ ATENÇÃO — Pontos de melhoria identificados"
        )
    )
    meeting_resp = MeetingValidationResponse(
        query_id=resp.query_id,
        meeting_title=request.meeting_title,
        summary=resp.answer[:600],
        policy_violations=resp.violations_found,
        decisions_analyzed=decisions,
        overall_compliance=overall,
        source_fragments=resp.source_fragments,
        agent_timeline=resp.agent_timeline,
        metrics=resp.metrics,
        timestamp=resp.timestamp,
    )
    try:
        pdf_bytes = gen_pdf(meeting_resp)
        fname = f"reuniao-conformidade-{meeting_resp.query_id[:8]}.pdf"
        return StreamingResponse(
            iter([pdf_bytes]),
            media_type="application/pdf",
            headers={"Content-Disposition": f"attachment; filename={fname}"},
        )
    except Exception as e:
        raise HTTPException(500, f"Erro ao gerar PDF: {str(e)}")


@meetings_router.post("/validate", response_model=MeetingValidationResponse)
async def validate_meeting(request: MeetingValidationRequest):
    from ..agents.orchestrator import AgenteOrquestrador as Orc
    from ..models.schemas import QueryRequest as QR
    orc = Orc()
    qreq = QR(
        query=(
            f"Analise a conformidade desta reunião:\n"
            f"Título: {request.meeting_title or 'Sem título'}\n"
            f"Participantes: {', '.join(request.participants or [])}\n"
            f"Data: {request.meeting_date or 'Não informada'}\n\n"
            f"Transcrição:\n{request.transcript[:3000]}"
        )
    )
    resp = await orc.process(qreq)

    decisions = []
    for violation in resp.violations_found:
        decisions.append({
            "decision": violation.clause_reference,
            "compliance_status": violation.severity,
            "issues": [violation.violation_description],
            "recommendations": [violation.recommendation or ""],
        })

    overall = (
        "✅ CONFORME — Reunião dentro das políticas"
        if not resp.violations_found
        else (
            "🔴 NÃO CONFORME — Violações críticas identificadas"
            if any(v.severity == "high" for v in resp.violations_found)
            else "⚠️ ATENÇÃO — Pontos de melhoria identificados"
        )
    )

    return MeetingValidationResponse(
        query_id=resp.query_id,
        meeting_title=request.meeting_title,
        summary=resp.answer[:600],
        policy_violations=resp.violations_found,
        decisions_analyzed=decisions,
        overall_compliance=overall,
        source_fragments=resp.source_fragments,
        agent_timeline=resp.agent_timeline,
        metrics=resp.metrics,
        timestamp=resp.timestamp,
    )


# ══════════════════════════════════════════════════════════════════════════════
# BENCHMARK ROUTER  (inalterado da v2)
# ══════════════════════════════════════════════════════════════════════════════
benchmark_router = APIRouter(prefix="/benchmark", tags=["benchmark"])


@benchmark_router.post("/compare", response_model=BenchmarkResponse)
async def benchmark_compare(request: BenchmarkRequest):
    from ..agents.orchestrator import AgenteOrquestrador as Orc
    from ..agents.specialists import AgenteJuridico
    from ..models.schemas import QueryRequest as QR, AgentType

    multi_req = QR(query=request.query)
    single_req = QR(query=request.query, active_agents=[AgentType.JURIDICO])

    multi_resp, single_resp = await asyncio.gather(
        Orc().process(multi_req),
        Orc().process(single_req),
    )

    conf_delta = (multi_resp.metrics.confidence_score - single_resp.metrics.confidence_score)
    return BenchmarkResponse(
        query=request.query,
        single_agent=single_resp,
        multi_agent=multi_resp,
        comparison={
            "winner": "multi_agent" if conf_delta > 0.02 else "similar",
            "confidence_improvement": conf_delta,
            "violations_delta": len(multi_resp.violations_found) - len(single_resp.violations_found),
            "fragments_delta": len(multi_resp.source_fragments) - len(single_resp.source_fragments),
            "latency_delta_ms": multi_resp.metrics.latency_ms - single_resp.metrics.latency_ms,
        },
    )


# ══════════════════════════════════════════════════════════════════════════════
# REPORTS ROUTER  (inalterado da v2)
# ══════════════════════════════════════════════════════════════════════════════
reports_router = APIRouter(prefix="/reports", tags=["reports"])


@reports_router.post("/pdf")
async def generate_pdf_report(request: QueryRequest):
    try:
        response = await orchestrator.process(request)
        pdf_bytes = generate_forensic_pdf(response)
        return StreamingResponse(
            iter([pdf_bytes]),
            media_type="application/pdf",
            headers={"Content-Disposition": "attachment; filename=rag-forense-relatorio.pdf"},
        )
    except Exception as e:
        raise HTTPException(500, f"Erro ao gerar PDF: {str(e)}")


# ══════════════════════════════════════════════════════════════════════════════
# AUDIT ROUTER  (inalterado da v2)
# ══════════════════════════════════════════════════════════════════════════════
audit_router = APIRouter(prefix="/audit", tags=["audit"])


@audit_router.get("/trail")
async def get_audit_trail(limit: int = 50):
    entries = await audit.get_audit_trail(limit=limit)
    return {"entries": entries, "count": len(entries)}


@audit_router.get("/trail/export")
async def export_audit_csv():
    async def generate():
        yield "timestamp,query_id,query,agents,violations,confidence,safety_blocked\n"
        entries = await audit.get_audit_trail(limit=500)
        for e in entries:
            agents = "|".join(e.get("agents_activated", []))
            query = e.get("query", "").replace('"', "'")
            yield (
                f'"{e.get("timestamp","")}",'
                f'"{e.get("query_id","")}",'
                f'"{query}",'
                f'"{agents}",'
                f'{e.get("violations_count",0)},'
                f'{e.get("confidence_score",0)},'
                f'{e.get("safety_blocked",False)}\n'
            )
    return StreamingResponse(
        generate(), media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=audit_trail.csv"},
    )


@audit_router.get("/alerts")
async def get_proactive_alerts(limit: int = 20):
    alerts = await audit.get_proactive_alerts(limit=limit)
    return {"alerts": alerts, "count": len(alerts)}


# ══════════════════════════════════════════════════════════════════════════════
# METRICS ROUTER  (inalterado da v2)
# ══════════════════════════════════════════════════════════════════════════════
metrics_router = APIRouter(prefix="/metrics", tags=["metrics"])


@metrics_router.get("/summary")
async def get_summary():
    return await audit.get_metrics_summary()


@metrics_router.delete("/clear")
async def clear_metrics():
    deleted = await audit.clear_metrics()
    return {"deleted": deleted, "container": "query-metrics"}


@audit_router.delete("/clear")
async def clear_audit():
    deleted = await audit.clear_audit()
    return {"deleted": deleted, "container": "audit-trail"}


@audit_router.delete("/alerts/clear")
async def clear_alerts():
    deleted = await audit.clear_alerts()
    return {"deleted": deleted, "container": "proactive-alerts"}


@metrics_router.delete("/clear-all")
async def clear_all():
    result = await audit.clear_all()
    return {"deleted": result}


@metrics_router.get("/health")
async def health():
    s = settings
    services = {
        "azure_openai":           bool(s.AZURE_OPENAI_ENDPOINT),
        "azure_search":           bool(s.AZURE_SEARCH_ENDPOINT),
        "document_intelligence":  bool(s.AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT),
        "content_safety":         bool(s.AZURE_CONTENT_SAFETY_ENDPOINT),
        "cosmos_db":              bool(s.AZURE_COSMOS_ENDPOINT),
        "blob_storage":           bool(s.AZURE_STORAGE_CONNECTION_STRING),
        "key_vault":              bool(s.AZURE_KEY_VAULT_URL),
        "managed_identity":       s.USE_MANAGED_IDENTITY,
        "semantic_cache":         s.SEMANTIC_CACHE_ENABLED,
    }
    configured = sum(1 for k, v in services.items() if v and k != "semantic_cache")
    return {
        "status":              "healthy" if configured >= 5 else "degraded",
        "services":            services,
        "services_configured": f"{configured}/{len(services) - 1}",
        "version":             s.APP_VERSION,
        "agents":              [a.value for a in AgentType],
    }
