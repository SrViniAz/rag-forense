"""
Classe base dos agentes especialistas — RAG Forense v2.1

Melhorias v2.1:
- FRAG IDs com namespace por agente (JUR-F1, FIN-F2...) para rastreabilidade ponta-a-ponta
- Score normalizado pelo máximo do batch (remove piso fixo de 0.5)
- Filtro contextual para índice de contratos externos (evita context bleeding)
- Self-critique loop para respostas com violações de alta severidade
- Chain-of-thought estruturado antes da resposta final
"""
import json, time, uuid, logging
from datetime import datetime, timezone
from typing import List, Optional, Tuple
from openai import AsyncAzureOpenAI
from ..services.search_service import SearchService, SearchResult
from ..models.schemas import (
    AgentType, AgentEvent, SourceFragment, ViolationFound,
    DocumentType, RiskLevel,
)
from ..config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

openai_client = AsyncAzureOpenAI(
    azure_endpoint=settings.AZURE_OPENAI_ENDPOINT,
    api_key=settings.AZURE_OPENAI_API_KEY,
    api_version=settings.AZURE_OPENAI_API_VERSION,
)

# Keywords que indicam que a query se refere a um contrato específico de fornecedor.
# Apenas nesses casos o índice de contratos externos é incluído.
_CONTRACT_KEYWORDS = [
    "contrato", "cláusula", "aditivo", "subempreiteira", "fornecedor",
    "acoforte", "açoforte", "concremix", "medição", "entrega", "obra",
    "pagamento antecipado", "mobilização", "reajuste", "multa por atraso",
    "certidões", "inss", "fgts", "cndt",
]

_VIOLATION_PROMPT = """Analise a resposta e extraia violações em JSON.
Resposta: {answer}
Fontes: {sources}
Retorne JSON array (pode ser vazio []):
[{{"clause_reference":"...","clause_text":"máx 200 chars","violation_description":"...","severity":"high|medium|low","legal_basis":"...","recommendation":"...","supporting_fragment_ids":[]}}]
APENAS o JSON."""

_CRITIQUE_PROMPT = """Você acabou de produzir a seguinte análise jurídico-regulatória:

{answer}

FRAGMENTOS DISPONÍVEIS:
{context}

Revise criticamente verificando:
1. Existe alguma afirmação que CONTRADIZ os fragmentos acima? Se sim, corrija.
2. Alguma violação de ALTA severidade foi deixada de fora com base nos fragmentos?
3. Os cálculos financeiros (se houver) estão corretos?

Se a análise está correta e completa, responda EXATAMENTE: ANÁLISE_VALIDADA
Se há problemas, reescreva a análise completa corrigida (sem repetir esta instrução)."""


class BaseAgent:
    agent_type: AgentType = AgentType.ORCHESTRATOR
    # Índices de referência (políticas, normas, jurisprudência) — sempre consultados
    base_indexes: List[str] = []
    system_prompt: str = (
        "Você é um assistente de análise documental. "
        "Responda com base APENAS nos fragmentos fornecidos. Cite usando [FRAG-N]."
    )

    def __init__(self):
        self.search = SearchService()

    # ── Índice de contratos externos: incluído apenas quando relevante ─────────
    def _active_indexes(self, query: str) -> List[str]:
        """
        Retorna os índices a consultar para esta query.
        O índice de contratos externos só é adicionado quando a query
        contém keywords contratuais (≥2 ocorrências), evitando context bleeding
        em consultas de compliance/ética não relacionadas a contratos.
        """
        q = query.lower()
        hits = sum(1 for kw in _CONTRACT_KEYWORDS if kw in q)
        indexes = list(self.base_indexes)
        if hits >= 2:
            ext = settings.AZURE_SEARCH_INDEX_CONTRATOS_EXTERNOS
            if ext not in indexes:
                indexes.append(ext)
        return indexes

    # ── Execução principal ────────────────────────────────────────────────────
    async def run(
        self,
        query: str,
        document_ids: Optional[List[str]] = None,
        global_offset: int = 0,
    ) -> Tuple[str, List[SearchResult], List[AgentEvent]]:
        timeline: List[AgentEvent] = []
        t0 = datetime.now(timezone.utc)
        ts = time.time()

        active_idx = self._active_indexes(query)
        results = await self.search.hybrid_search(
            query=query, index_names=active_idx,
            document_ids=document_ids, top_k=settings.MAX_CHUNKS_PER_QUERY,
        )
        search_ms = int((time.time() - ts) * 1000)
        timeline.append(AgentEvent(
            agent=self.agent_type, event="busca_hibrida",
            started_at=t0, ended_at=datetime.now(timezone.utc),
            duration_ms=search_ms, fragments_found=len(results),
            detail=f"{len(results)} fragmentos em {active_idx}",
        ))

        if not results:
            return "", results, timeline

        context = self._build_context(results, global_offset)
        t1 = datetime.now(timezone.utc)
        ts2 = time.time()

        answer = await self._generate(query, context)

        # Self-critique: revisa respostas longas para reduzir alucinação
        if len(answer) > 400:
            answer = await self._self_critique(answer, context)

        gen_ms = int((time.time() - ts2) * 1000)
        timeline.append(AgentEvent(
            agent=self.agent_type, event="geracao_resposta",
            started_at=t1, ended_at=datetime.now(timezone.utc),
            duration_ms=gen_ms, fragments_found=len(results),
            detail=f"GPT-4o · {len(answer)} chars gerados",
        ))

        return answer, results, timeline

    # ── Extração de violações ─────────────────────────────────────────────────
    async def extract_violations(
        self, answer: str, results: List[SearchResult], global_offset: int = 0
    ) -> List[ViolationFound]:
        agent_prefix = self.agent_type.value.replace("AGENT-", "")
        sources = "\n".join([
            f"{agent_prefix}-F{global_offset + i + 1}: {r.document_name} p.{r.page_number} [{r.section or ''}]"
            for i, r in enumerate(results)
        ])
        prompt = _VIOLATION_PROMPT.format(answer=answer, sources=sources)
        try:
            resp = await openai_client.chat.completions.create(
                model=settings.AZURE_OPENAI_DEPLOYMENT_CHAT,
                messages=[
                    {"role": "system", "content": "Extrai violações jurídicas em JSON."},
                    {"role": "user", "content": prompt},
                ],
                temperature=0.0, max_tokens=1500,
                response_format={"type": "json_object"},
            )
            raw = json.loads(resp.choices[0].message.content)
            items = raw if isinstance(raw, list) else raw.get("violations", [])
            return [ViolationFound(
                violation_id=str(uuid.uuid4()),
                clause_reference=v.get("clause_reference", "N/A"),
                clause_text=v.get("clause_text", "")[:500],
                violation_description=v.get("violation_description", ""),
                severity=RiskLevel(v.get("severity", "medium")),
                legal_basis=v.get("legal_basis"),
                recommendation=v.get("recommendation"),
                supporting_fragments=v.get("supporting_fragment_ids", []),
                agent_source=self.agent_type,
            ) for v in items]
        except Exception:
            return []

    # ── Construção de fragmentos com ID global e score real ───────────────────
    def build_fragments(
        self, results: List[SearchResult], global_offset: int = 0
    ) -> List[SourceFragment]:
        """
        Cria SourceFragments com:
        - ID namespaceado (ex: JUR-F1, FIN-F3) para rastreabilidade ponta-a-ponta
        - Score normalizado pelo máximo do batch (sem piso fixo de 0.5)
        """
        frags = []
        agent_prefix = self.agent_type.value.replace("AGENT-", "")

        # Normalizar pelo score máximo do batch para scores comparáveis
        max_score = max((r.score for r in results), default=1.0) or 1.0

        for i, r in enumerate(results):
            dt_val = r.document_type if r.document_type in [e.value for e in DocumentType] else "policy"
            # Score real: proporcional ao máximo do batch, sem piso artificial
            normalized_score = round(min(r.score / max_score, 1.0), 2)

            frags.append(SourceFragment(
                fragment_id=f"{agent_prefix}-F{global_offset + i + 1}",
                document_id=r.document_id,
                document_name=r.document_name,
                document_type=DocumentType(dt_val),
                page_number=r.page_number,
                section=r.section,
                text=r.text[:500] + ("..." if len(r.text) > 500 else ""),
                relevance_score=normalized_score,
                agent_source=self.agent_type,
            ))
        return frags

    # ── Contexto para o LLM com IDs namespaceados ─────────────────────────────
    def _build_context(self, results: List[SearchResult], global_offset: int = 0) -> str:
        agent_prefix = self.agent_type.value.replace("AGENT-", "")
        return "\n\n---\n\n".join([
            (
                f"[{agent_prefix}-F{global_offset + i + 1}] "
                f"({r.document_name} | p.{r.page_number}"
                f"{' | ' + r.section if r.section else ''})\n{r.text}"
            )
            for i, r in enumerate(results)
        ])

    # ── Geração com chain-of-thought estruturado ──────────────────────────────
    async def _generate(self, query: str, context: str) -> str:
        cot_instruction = (
            "\n\nAntes de responder, raciocine internamente:\n"
            "1. Quais fragmentos são diretamente relevantes para a pergunta?\n"
            "2. Existe alguma violação explícita nos fragmentos? Com qual evidência?\n"
            "3. Qual a severidade e o impacto prático?\n"
            "Em seguida, produza a resposta final no formato indicado, "
            "citando obrigatoriamente os IDs de fragmento (ex: [JUR-F1])."
        )
        resp = await openai_client.chat.completions.create(
            model=settings.AZURE_OPENAI_DEPLOYMENT_CHAT,
            messages=[
                {"role": "system", "content": self.system_prompt + cot_instruction},
                {"role": "user", "content": f"PERGUNTA:\n{query}\n\nFRAGMENTOS:\n{context}\n\nResponda com base APENAS nos fragmentos acima."},
            ],
            temperature=0.1, max_tokens=2000,
        )
        return resp.choices[0].message.content

    # ── Self-critique: segunda passagem para reduzir alucinação ──────────────
    async def _self_critique(self, answer: str, context: str) -> str:
        """
        Passa a resposta por uma segunda chamada LLM que verifica contradições
        com os fragmentos e completude das violações de alta severidade.
        Retorna a resposta original se validada, ou a versão corrigida.
        """
        try:
            resp = await openai_client.chat.completions.create(
                model=settings.AZURE_OPENAI_DEPLOYMENT_CHAT,
                messages=[
                    {"role": "system", "content": self.system_prompt},
                    {"role": "user", "content": _CRITIQUE_PROMPT.format(
                        answer=answer[:1800], context=context[:3000]
                    )},
                ],
                temperature=0.0, max_tokens=2000,
            )
            result = resp.choices[0].message.content.strip()
            if result == "ANÁLISE_VALIDADA":
                return answer
            # Resposta corrigida pelo próprio agente
            logger.info(f"{self.agent_type}: self-critique gerou versão corrigida")
            return result
        except Exception as e:
            logger.warning(f"{self.agent_type}: self-critique falhou — {e}")
            return answer
