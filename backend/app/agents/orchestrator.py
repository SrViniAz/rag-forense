"""
Agente Orquestrador — RAG Forense v2.1
Analisa intenção, roteia para especialistas, coordena execução paralela,
aciona validador e sintetiza resposta final com Agent Timeline.

Melhorias v2.1:
- FRAG IDs globais com namespace (JUR-F1, FIN-F3...) passados via global_offset
- Extração de violações totalmente paralela (asyncio.gather)
- Roteamento com intent classifier LLM (fallback para keyword matching)
- Cache semântico: consulta antes de processar, grava após resposta
- Deduplicação de violações: mesma clause_reference não aparece duplicada
"""
import asyncio, json, time, uuid, logging
from datetime import datetime, timezone
from typing import List, Optional, Tuple, Dict
from openai import AsyncAzureOpenAI
from ..agents.specialists import AgenteJuridico, AgenteFinanceiro, AgenteCompliance, AgenteSaude
from ..agents.validador import AgenteValidador
from ..services.safety_service import ContentSafetyService
from ..services.cache_service import SemanticCacheService
from ..models.schemas import (
    AgentType, AgentEvent, QueryRequest, QueryResponse,
    RAGMetrics, RiskLevel, SafetyResult, ViolationFound, SourceFragment,
)
from ..config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

openai_client = AsyncAzureOpenAI(
    azure_endpoint=settings.AZURE_OPENAI_ENDPOINT,
    api_key=settings.AZURE_OPENAI_API_KEY,
    api_version=settings.AZURE_OPENAI_API_VERSION,
)

# ── Roteamento por keywords (fallback quando intent classifier falha) ─────────
ROUTING_KEYWORDS = {
    AgentType.JURIDICO: [
        "contrato", "cláusula", "multa", "rescisão", "prazo contratual",
        "penalidade", "violação contratual", "inadimplência", "foro",
        "arbitragem", "propriedade intelectual", "confidencialidade",
        "indenização", "vigência", "aditivo", "subcontrat",
        "atraso", "descumprimento", "prorrogação", "prazo",
        "regulariz", "implicação", "válido", "anulável", "nulo",
        "jurídico", "jurídica", "legislação", "lei ", "acórdão",
        "responsabilidade", "solidár", "responsável",
    ],
    AgentType.FINANCEIRO: [
        "alçada", "aprovação", "reembolso", "pagamento", "orçamento",
        "nota fiscal", "conciliação", "fraude", "desvio", "reajuste",
        "fornecedor", "fatura", "glosa", "despesa", "ipca", "igpm", "incc",
        "custo", "financeiro", "cotação", "medição", "medic",
        "certidão", "certidões", "fgts", "inss", "cndt", "regularidade fiscal",
        "antecipação", "mobilização", "adiantamento",
        "valor", "excesso", "limite", "percentual",
    ],
    AgentType.COMPLIANCE: [
        "lgpd", "dados pessoais", "incidente", "anpd",
        "sigilo", "privacidade", "dpo", "titular",
        "corrupção", "lavagem", "ética", "conflito de interesse",
        "denúncia", "kyc", "coaf", "pld", "compliance", "anticorrupção",
        "presente", "brinde", "ingresso", "mimo", "vantagem",
        "governança", "política interna", "conselho de administração",
        "ceo", "diretoria", "autorização", "regulariz",
    ],
    AgentType.SAUDE: [
        "acidente", "atestado", "epi", "nr-", "cat", "ergonomia",
        "assédio", "afastamento", "exame médico", "pcmso", "pgr",
        "saúde mental", "burnout", "sst", "sesmt", "cipa",
        "doença ocupacional", "trabalho em altura", "nr ",
        "notificação", "notificar", "acidente sem",
        "canteiro", "operário", "trabalhador", "fratura", "lesão",
        "ferimento", "queda", "altura", "pcmat",
    ],
}

COMPLEXITY_THRESHOLD = 3
MULTI_DOMAIN_BOOST = True

# ── Intent classifier LLM ────────────────────────────────────────────────────
_INTENT_PROMPT = """Classifique a consulta nos domínios necessários para respondê-la.
Domínios disponíveis: JURIDICO, FINANCEIRO, COMPLIANCE, SAUDE
Seja conservador: inclua apenas domínios com impacto DIRETO na resposta.

Retorne APENAS JSON:
{{"domains": ["JURIDICO", "FINANCEIRO"], "reasoning": "motivo em 1 frase"}}

Consulta: {query}"""


async def _route_llm(query: str) -> Optional[List[AgentType]]:
    """
    Classifica a query via LLM para roteamento preciso.
    Retorna None em caso de falha (fallback para keyword matching).
    """
    try:
        resp = await openai_client.chat.completions.create(
            model=settings.AZURE_OPENAI_DEPLOYMENT_CHAT,
            messages=[
                {"role": "system", "content": "Você classifica consultas jurídico-empresariais em domínios especializados."},
                {"role": "user", "content": _INTENT_PROMPT.format(query=query[:500])},
            ],
            temperature=0.0, max_tokens=150,
            response_format={"type": "json_object"},
        )
        data = json.loads(resp.choices[0].message.content)
        domains = data.get("domains", [])
        mapping = {
            "JURIDICO": AgentType.JURIDICO,
            "FINANCEIRO": AgentType.FINANCEIRO,
            "COMPLIANCE": AgentType.COMPLIANCE,
            "SAUDE": AgentType.SAUDE,
        }
        result = [mapping[d] for d in domains if d in mapping]
        logger.info(f"Intent classifier: {domains} — {data.get('reasoning', '')}")
        return result if result else None
    except Exception as e:
        logger.warning(f"Intent classifier falhou: {e} — usando keyword matching")
        return None


class AgenteOrquestrador:
    def __init__(self):
        self.safety = ContentSafetyService()
        self.jur = AgenteJuridico()
        self.fin = AgenteFinanceiro()
        self.com = AgenteCompliance()
        self.sau = AgenteSaude()
        self.val = AgenteValidador()
        self.cache = SemanticCacheService()

    def _route_keywords(self, query: str) -> List[AgentType]:
        """Roteamento por keywords — fallback do intent classifier."""
        q_lower = query.lower()
        selected = []
        domain_hits: Dict[AgentType, int] = {}

        for agent, keywords in ROUTING_KEYWORDS.items():
            hits = sum(1 for kw in keywords if kw in q_lower)
            if hits > 0:
                selected.append(agent)
                domain_hits[agent] = hits

        if MULTI_DOMAIN_BOOST and len(selected) >= COMPLEXITY_THRESHOLD:
            logger.info(f"_route: multi-domínio ({len(selected)}) → todos os agentes")
            return [AgentType.JURIDICO, AgentType.FINANCEIRO, AgentType.COMPLIANCE, AgentType.SAUDE]

        if not selected:
            return [AgentType.JURIDICO, AgentType.FINANCEIRO, AgentType.COMPLIANCE, AgentType.SAUDE]

        logger.info(f"_route: keywords={[a.value for a in selected]}, hits={domain_hits}")
        return selected

    async def _route(self, query: str, forced_agents: Optional[List[AgentType]] = None) -> List[AgentType]:
        """
        Roteamento em 3 camadas:
        1. Forçado: lista explícita da request
        2. Intent classifier LLM (preciso, baixa latência — ~200ms)
        3. Keyword matching (fallback robusto)
        """
        if forced_agents:
            return forced_agents
        llm_result = await _route_llm(query)
        if llm_result:
            return llm_result
        return self._route_keywords(query)

    async def process(self, request: QueryRequest) -> QueryResponse:
        start_time = time.time()
        query_id = str(uuid.uuid4())
        timeline: List[AgentEvent] = []

        # ── 1. Safety check input ─────────────────────────────────────────────
        t0 = datetime.now(timezone.utc)
        safety_in = await self.safety.check_text(request.query)
        timeline.append(AgentEvent(
            agent=AgentType.ORCHESTRATOR, event="safety_check_input",
            started_at=t0, ended_at=datetime.now(timezone.utc),
            duration_ms=int((time.time() - start_time) * 1000),
            detail="Content Safety + PII scan",
        ))
        if not safety_in.is_safe:
            return self._rejected(query_id, request.query, safety_in, timeline, start_time)

        # ── 2. Cache semântico ────────────────────────────────────────────────
        if settings.SEMANTIC_CACHE_ENABLED:
            cached = await self.cache.get(request.query)
            if cached:
                logger.info(f"Cache HIT para query: {request.query[:60]}...")
                timeline.append(AgentEvent(
                    agent=AgentType.ORCHESTRATOR, event="cache_hit",
                    started_at=datetime.now(timezone.utc), ended_at=datetime.now(timezone.utc),
                    duration_ms=1, detail="Resposta recuperada do cache semântico",
                ))
                # Reconstrói resposta do cache com novo query_id e timestamp
                cached["query_id"] = query_id
                cached["timestamp"] = datetime.now(timezone.utc).isoformat()
                cached["processing_time_ms"] = int((time.time() - start_time) * 1000)
                try:
                    return QueryResponse(**cached)
                except Exception:
                    pass  # cache inválido → processar normalmente

        # ── 3. Roteamento ─────────────────────────────────────────────────────
        active_agents = await self._route(request.query, request.active_agents)
        t_route = datetime.now(timezone.utc)
        timeline.append(AgentEvent(
            agent=AgentType.ORCHESTRATOR, event="roteamento",
            started_at=t_route, ended_at=datetime.now(timezone.utc),
            duration_ms=1,
            detail=f"Agentes ativados: {[a.value for a in active_agents]}",
        ))

        # ── 4. Execução paralela dos especialistas ────────────────────────────
        agent_map = {
            AgentType.JURIDICO:    self.jur,
            AgentType.FINANCEIRO:  self.fin,
            AgentType.COMPLIANCE:  self.com,
            AgentType.SAUDE:       self.sau,
        }

        # Calcula offsets globais para FRAG IDs únicos entre agentes
        agent_offsets: Dict[AgentType, int] = {}
        offset = 0
        for agent in active_agents:
            agent_offsets[agent] = offset
            offset += settings.MAX_CHUNKS_PER_QUERY

        tasks = {
            agent: agent_map[agent].run(
                request.query, request.document_ids,
                global_offset=agent_offsets[agent]
            )
            for agent in active_agents if agent in agent_map
        }

        results_map: Dict[AgentType, Tuple] = {}
        if tasks:
            outputs = await asyncio.gather(*list(tasks.values()), return_exceptions=True)
            for agent, output in zip(list(tasks.keys()), outputs):
                if isinstance(output, Exception):
                    logger.error(f"Agente {agent} falhou: {output}")
                    results_map[agent] = ("", [], [])
                else:
                    results_map[agent] = output
                    _, _, agent_timeline = output
                    timeline.extend(agent_timeline)

        # ── 5. Consolida fragmentos ───────────────────────────────────────────
        all_fragments: List[SourceFragment] = []
        agent_answers: Dict[AgentType, str] = {}
        chunks_retrieved = 0

        for agent, (answer, search_results, _) in results_map.items():
            if answer:
                agent_answers[agent] = answer
                frags = agent_map[agent].build_fragments(
                    search_results, global_offset=agent_offsets[agent]
                )
                all_fragments.extend(frags)
                chunks_retrieved += len(search_results)

        # ── 6. Extração de violações em paralelo ──────────────────────────────
        violation_tasks = []
        violation_agents = []
        for agent, (answer, search_results, _) in results_map.items():
            if answer:
                violation_tasks.append(
                    agent_map[agent].extract_violations(
                        answer, search_results,
                        global_offset=agent_offsets[agent]
                    )
                )
                violation_agents.append(agent)

        raw_violations_list = await asyncio.gather(*violation_tasks, return_exceptions=True)
        all_violations: List[ViolationFound] = []
        for agent, result in zip(violation_agents, raw_violations_list):
            if isinstance(result, list):
                all_violations.extend(result)

        # Deduplicação de violações: mesma clause_reference não aparece duas vezes
        seen_clauses: set = set()
        deduped_violations: List[ViolationFound] = []
        for v in sorted(all_violations, key=lambda x: {"high": 0, "medium": 1, "low": 2}.get(x.severity, 3)):
            key = (v.clause_reference, v.violation_description[:80])
            if key not in seen_clauses:
                seen_clauses.add(key)
                deduped_violations.append(v)

        if not agent_answers:
            return self._no_context(query_id, request.query, timeline, start_time)

        # ── 7. Validação e síntese (AGENT-VAL) ───────────────────────────────
        t_val = datetime.now(timezone.utc)
        ts_val = time.time()
        val_result = await self.val.validate_and_synthesize(
            query=request.query,
            agent_answers=agent_answers,
            all_fragments=all_fragments,
            all_violations=deduped_violations,
        )
        val_ms = int((time.time() - ts_val) * 1000)
        timeline.append(AgentEvent(
            agent=AgentType.VALIDADOR, event="validacao_sintese",
            started_at=t_val, ended_at=datetime.now(timezone.utc),
            duration_ms=val_ms,
            fragments_found=len(all_fragments),
            detail=f"Confiança: {int(val_result['confidence'] * 100)}% · Conflitos: {len(val_result['conflicts'])} · Violações: {len(deduped_violations)}",
        ))

        # ── 8. Safety check output ────────────────────────────────────────────
        safety_out = await self.safety.check_response(val_result["answer"])
        if not safety_out.is_safe:
            return self._rejected(query_id, request.query, safety_out, timeline, start_time)

        # ── 9. Monta resposta final ───────────────────────────────────────────
        elapsed = int((time.time() - start_time) * 1000)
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

        response = QueryResponse(
            query_id=query_id,
            query=request.query,
            answer=val_result["answer"],
            violations_found=deduped_violations,
            conflicts_found=val_result["conflicts"],
            source_fragments=sorted(all_fragments, key=lambda f: f.relevance_score, reverse=True)[:12],
            agent_timeline=timeline,
            metrics=metrics,
            safety_input=safety_in,
            safety_output=safety_out,
            timestamp=datetime.now(timezone.utc),
            processing_time_ms=elapsed,
        )

        # ── 10. Grava no cache semântico ──────────────────────────────────────
        if settings.SEMANTIC_CACHE_ENABLED:
            try:
                await self.cache.set(request.query, response.model_dump(mode="json"))
            except Exception as e:
                logger.warning(f"Cache write falhou: {e}")

        return response

    # ── Helpers ───────────────────────────────────────────────────────────────
    def _rejected(self, qid, query, safety, timeline, start) -> QueryResponse:
        elapsed = int((time.time() - start) * 1000)
        safe = SafetyResult(is_safe=True)
        return QueryResponse(
            query_id=qid, query=query,
            answer=f"🚫 {safety.message or 'Bloqueado pela política de segurança.'}",
            violations_found=[], conflicts_found=[], source_fragments=[],
            agent_timeline=timeline,
            metrics=RAGMetrics(
                confidence_score=0.0, faithfulness_score=0.0,
                context_relevance_score=0.0, answer_relevance_score=0.0,
                hallucination_risk=RiskLevel.NONE, chunks_retrieved=0,
                chunks_used=0, latency_ms=elapsed,
            ),
            safety_input=safety, safety_output=safe,
            rejected=True, rejection_reason=safety.message,
            timestamp=datetime.now(timezone.utc), processing_time_ms=elapsed,
        )

    def _no_context(self, qid, query, timeline, start) -> QueryResponse:
        elapsed = int((time.time() - start) * 1000)
        safe = SafetyResult(is_safe=True)
        return QueryResponse(
            query_id=qid, query=query,
            answer="❌ Não encontrei documentos relevantes na base para esta consulta. Verifique se os documentos foram indexados ou reformule a pergunta.",
            violations_found=[], conflicts_found=[], source_fragments=[],
            agent_timeline=timeline,
            metrics=RAGMetrics(
                confidence_score=0.05, faithfulness_score=0.0,
                context_relevance_score=0.0, answer_relevance_score=0.0,
                hallucination_risk=RiskLevel.HIGH, chunks_retrieved=0,
                chunks_used=0, latency_ms=elapsed,
            ),
            safety_input=safe, safety_output=safe,
            timestamp=datetime.now(timezone.utc), processing_time_ms=elapsed,
        )
