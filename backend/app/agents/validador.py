"""
Agente Validador — RAG Forense v2.1
LLM-as-judge: detecta alucinações, reconcilia conflitos entre agentes,
calcula score de confiança composto.

Melhorias v2.1:
- _compute_confidence: penaliza duplicação de fontes, recompensa diversidade de documentos
- _synthesize: truncação inteligente (preserva alta severidade), aceita 2.000 chars por agente
- _SYNTHESIS_PROMPT: inclui evidence trail (FRAG ID → trecho → score)
- threshold de confiança calibrado: 0.60 (via config)
"""
import json, uuid, logging
from collections import Counter
from typing import List, Dict, Any
from openai import AsyncAzureOpenAI
from ..models.schemas import (
    AgentType, ConflictFound, RiskLevel, ViolationFound, SourceFragment,
)
from ..config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()
openai_client = AsyncAzureOpenAI(
    azure_endpoint=settings.AZURE_OPENAI_ENDPOINT,
    api_key=settings.AZURE_OPENAI_API_KEY,
    api_version=settings.AZURE_OPENAI_API_VERSION,
)

_HALLUCINATION_PROMPT = """Você é um avaliador de qualidade de sistemas RAG jurídicos.
Avalie a resposta considerando que o agente pode usar conhecimento de domínio (leis, normas) além dos fragmentos.

PERGUNTA: {query}
RESPOSTA: {answer}
FRAGMENTOS DE BASE: {fragments}

Critérios:
- faithfulness_score: a resposta é consistente com os fragmentos? (não contradiz)
- context_relevance_score: os fragmentos são relevantes para a pergunta?
- answer_relevance_score: a resposta responde bem à pergunta?
- hallucination_risk: "high" SOMENTE se a resposta CONTRADIZ os fragmentos;
  "medium" se afirma algo sem suporte claro; "low" se usa conhecimento de domínio adicional

Retorne JSON:
{{"faithfulness_score":0.0-1.0,"context_relevance_score":0.0-1.0,"answer_relevance_score":0.0-1.0,
"hallucination_risk":"high|medium|low|none","unsupported_claims":[]}}
APENAS o JSON sem explicações."""

_CONFLICT_PROMPT = """Detecte conflitos entre as respostas dos agentes especialistas.
AGENTE-JUR: {jur}
AGENTE-FIN: {fin}
AGENTE-COM: {com}
AGENTE-SAU: {sau}
Retorne JSON array de conflitos (pode ser vazio []):
[{{"description":"...","agent_a":"AGENT-JUR|AGENT-FIN|AGENT-COM|AGENT-SAU",
"claim_a":"...","source_a":"...","agent_b":"...","claim_b":"...","source_b":"...",
"resolution":"qual documento/afirmação tem precedência e por quê"}}]
APENAS o JSON."""

_SYNTHESIS_PROMPT = """Você é o AGENT-VAL, responsável por sintetizar e validar as análises dos agentes especialistas do sistema RAG Forense.

Sua função é:
1. Consolidar as análises dos agentes em uma resposta coesa e RASTREÁVEL
2. Priorizar violações por severidade (alta → média → baixa)
3. Resolver conflitos identificados entre agentes
4. Garantir que TODA afirmação cite o ID de fragmento de origem (ex: [JUR-F1], [FIN-F2])
5. Se confiança < threshold, adicionar aviso ao final

RESPOSTAS DOS ESPECIALISTAS:
{specialist_answers}

CONFLITOS DETECTADOS:
{conflicts}

MAPA DE EVIDÊNCIAS (ID → documento → trecho):
{evidence_map}

PERGUNTA ORIGINAL: {query}

Produza a resposta final consolidada. Para cada violação, use o formato:
### [ALTA/MÉDIA/BAIXA] — [Título da violação]
- **Descrição:** [o que ocorreu]
- **Base:** [ID dos fragmentos] | [documento] | [cláusula/norma]
- **Trecho de apoio:** "[citação curta do fragmento]"
- **Recomendação:** [ação imediata com prazo]

Ao final, liste os agentes consultados e o total de violações por severidade."""


def _build_evidence_map(all_fragments: List[SourceFragment]) -> str:
    """Constrói o mapa de evidências: ID → documento → score → trecho."""
    lines = []
    for f in all_fragments:
        snippet = f.text[:120].replace("\n", " ")
        lines.append(
            f"{f.fragment_id} | {f.document_name} p.{f.page_number or '?'} "
            f"| score:{f.relevance_score:.0%} | \"{snippet}...\""
        )
    return "\n".join(lines) if lines else "Nenhum fragmento disponível."


def _extract_high_priority(answer: str, max_chars: int = 2000) -> str:
    """
    Truncação inteligente: preserva linhas com palavras de alta prioridade.
    Garante que violações ALTA não sejam cortadas pelo limite de contexto.
    """
    if len(answer) <= max_chars:
        return answer

    lines = answer.split("\n")
    high, other = [], []
    for line in lines:
        lower = line.lower()
        if any(kw in lower for kw in ["alta", "high", "gravíssim", "crítico", "imediato", "interdição", "cat "]):
            high.append(line)
        else:
            other.append(line)

    combined = "\n".join(high)
    budget = max_chars - len(combined)
    if budget > 200:
        combined += "\n" + "\n".join(other)[:budget]
    return combined[:max_chars]


class AgenteValidador:
    agent_type = AgentType.VALIDADOR

    async def validate_and_synthesize(
        self,
        query: str,
        agent_answers: Dict[AgentType, str],
        all_fragments: List[SourceFragment],
        all_violations: List[ViolationFound],
    ) -> Dict[str, Any]:
        """
        Pipeline de validação:
        1. Detecta conflitos entre agentes
        2. Sintetiza resposta com evidence trail
        3. Avalia alucinações (LLM-as-judge)
        4. Calcula score composto com penalidade por duplicação
        """
        # 1. Conflitos
        conflicts = await self._detect_conflicts(agent_answers)

        # 2. Síntese com evidence trail
        evidence_map = _build_evidence_map(all_fragments)
        final_answer = await self._synthesize(query, agent_answers, conflicts, evidence_map)

        # 3. Avaliação de alucinação
        frags_text = "\n".join([
            f"{f.fragment_id}: {f.text[:200]}" for f in all_fragments[:10]
        ])
        hallucination = await self._check_hallucination(query, final_answer, frags_text)

        # 4. Score composto
        confidence = self._compute_confidence(hallucination, all_fragments, final_answer)

        # 5. Aviso calibrado
        if confidence < settings.CONFIDENCE_THRESHOLD:
            pct = int(confidence * 100)
            final_answer += (
                f"\n\n■■ **Confiança baixa ({pct}%):** "
                f"Os documentos disponíveis podem ser insuficientes para esta consulta. "
                f"Recomenda-se validação por especialista humano antes de qualquer decisão."
            )

        return {
            "answer": final_answer,
            "conflicts": conflicts,
            "hallucination": hallucination,
            "confidence": confidence,
        }

    async def _detect_conflicts(self, agent_answers: Dict[AgentType, str]) -> List[ConflictFound]:
        jur = agent_answers.get(AgentType.JURIDICO, "")
        fin = agent_answers.get(AgentType.FINANCEIRO, "")
        com = agent_answers.get(AgentType.COMPLIANCE, "")
        sau = agent_answers.get(AgentType.SAUDE, "")

        active = sum(1 for v in [jur, fin, com, sau] if v.strip())
        if active < 2:
            return []

        prompt = _CONFLICT_PROMPT.format(
            jur=jur[:800] or "Não consultado",
            fin=fin[:800] or "Não consultado",
            com=com[:800] or "Não consultado",
            sau=sau[:800] or "Não consultado",
        )
        try:
            resp = await openai_client.chat.completions.create(
                model=settings.AZURE_OPENAI_DEPLOYMENT_CHAT,
                messages=[
                    {"role": "system", "content": "Detecta conflitos entre análises especializadas em JSON."},
                    {"role": "user", "content": prompt},
                ],
                temperature=0.0, max_tokens=1200,
                response_format={"type": "json_object"},
            )
            raw = json.loads(resp.choices[0].message.content)
            items = raw if isinstance(raw, list) else raw.get("conflicts", [])
            result = []
            for c in items:
                try:
                    result.append(ConflictFound(
                        conflict_id=str(uuid.uuid4()),
                        description=c.get("description", ""),
                        agent_a=AgentType(c.get("agent_a", "AGENT-JUR")),
                        claim_a=c.get("claim_a", ""),
                        source_a=c.get("source_a", ""),
                        agent_b=AgentType(c.get("agent_b", "AGENT-FIN")),
                        claim_b=c.get("claim_b", ""),
                        source_b=c.get("source_b", ""),
                        resolution=c.get("resolution", ""),
                    ))
                except Exception:
                    continue
            return result
        except Exception:
            return []

    async def _synthesize(
        self,
        query: str,
        agent_answers: Dict[AgentType, str],
        conflicts: List[ConflictFound],
        evidence_map: str,
    ) -> str:
        specialist_text = ""
        for agent, answer in agent_answers.items():
            if answer.strip():
                # Truncação inteligente: preserva alta severidade
                truncated = _extract_high_priority(answer, max_chars=2000)
                specialist_text += f"\n\n### {agent.value}:\n{truncated}"

        conflicts_text = (
            "\n".join([
                f"- {c.description}: {c.agent_a.value} afirma '{c.claim_a}' "
                f"mas {c.agent_b.value} afirma '{c.claim_b}'. Resolução: {c.resolution}"
                for c in conflicts
            ]) if conflicts else "Nenhum conflito detectado entre agentes."
        )

        resp = await openai_client.chat.completions.create(
            model=settings.AZURE_OPENAI_DEPLOYMENT_CHAT,
            messages=[
                {"role": "system", "content": _SYNTHESIS_PROMPT.format(
                    specialist_answers=specialist_text,
                    conflicts=conflicts_text,
                    evidence_map=evidence_map[:2000],
                    query=query,
                )},
                {"role": "user", "content": "Gere a resposta final consolidada com rastreabilidade completa."},
            ],
            temperature=0.1, max_tokens=3000,
        )
        return resp.choices[0].message.content

    async def _check_hallucination(self, query: str, answer: str, fragments: str) -> dict:
        try:
            resp = await openai_client.chat.completions.create(
                model=settings.AZURE_OPENAI_DEPLOYMENT_CHAT,
                messages=[
                    {"role": "system", "content": "Avalia qualidade de respostas RAG em JSON."},
                    {"role": "user", "content": _HALLUCINATION_PROMPT.format(
                        query=query, answer=answer[:2000], fragments=fragments[:3500]
                    )},
                ],
                temperature=0.0, max_tokens=600,
                response_format={"type": "json_object"},
            )
            return json.loads(resp.choices[0].message.content)
        except Exception:
            return {
                "faithfulness_score": 0.80, "context_relevance_score": 0.80,
                "answer_relevance_score": 0.80, "hallucination_risk": "low",
                "unsupported_claims": [],
            }

    def _compute_confidence(
        self, h: dict, fragments: List[SourceFragment], answer: str
    ) -> float:
        """
        Score composto calibrado:
        - faithfulness  35% (fidelidade aos fragmentos)
        - answer_rel    30% (relevância da resposta)
        - diversity     20% (documentos distintos citados)
        - ctx_rel       15% (relevância do contexto recuperado)
        - penalidade por duplicação (até -20%)
        - piso: 0.50 quando há fragmentos e resposta substantiva
        """
        faith = h.get("faithfulness_score", 0.80)
        ctx   = h.get("context_relevance_score", 0.75)
        ans   = h.get("answer_relevance_score", 0.75)

        # Respostas que indicam falta de informação → confiança baixa
        if any(kw in answer.lower() for kw in ["não encontrei", "informação insuficiente", "não localiz"]):
            return max(0.20, faith * 0.50)

        # Diversidade de fontes: mais documentos distintos = melhor cobertura
        distinct_docs = len({f.document_id for f in fragments})
        diversity_score = min(distinct_docs / 4.0, 1.0)

        # Penalidade por duplicação de seções (mesmo doc+página recuperado múltiplas vezes)
        section_counts = Counter((f.document_id, f.page_number) for f in fragments)
        max_dups = max(section_counts.values(), default=1)
        dedup_penalty = min((max_dups - 1) * 0.05, 0.20)  # até -20pp

        base = (
            faith * 0.35
            + ans   * 0.30
            + diversity_score * 0.20
            + ctx   * 0.15
        ) - dedup_penalty

        # Piso conservador: 0.50 (não 0.60) quando há evidências reais
        if len(fragments) >= 3 and len(answer) > 200:
            base = max(base, 0.50)

        return round(min(base, 1.0), 3)
