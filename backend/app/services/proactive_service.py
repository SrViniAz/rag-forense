"""
Proactive Analysis Service — RAG Forense v2 (Wave 3 — #2)
Dispara análise forense automática ao indexar um novo documento.
Simula comportamento de Azure Function trigger em desenvolvimento.
"""
import asyncio
import uuid
from datetime import datetime, timezone
from typing import List
from ..models.schemas import (
    QueryRequest, ProactiveAlert, RiskLevel, ViolationFound,
)
from ..config import get_settings
import logging

logger = logging.getLogger(__name__)
settings = get_settings()

# Perguntas padrão de análise proativa — uma por domínio
PROACTIVE_QUERIES = [
    "Existem cláusulas contratuais que estabelecem penalidades, multas ou obrigações críticas neste documento?",
    "Existem obrigações financeiras, limites de aprovação ou condições de pagamento que precisam de atenção?",
    "Existem requisitos de compliance, LGPD, proteção de dados ou conformidade regulatória neste documento?",
    "Existem obrigações de saúde, segurança do trabalho ou NRs que precisam ser cumpridas?",
]


class ProactiveAnalysisService:
    async def analyze_document(
        self,
        document_id: str,
        document_name: str,
        document_type: str,
    ) -> ProactiveAlert:
        """
        Executa análise proativa completa no documento recém-indexado.
        Retorna alerta com violações detectadas automaticamente.
        """
        if not settings.PROACTIVE_ANALYSIS_ENABLED:
            return self._empty_alert(document_id, document_name)

        logger.info(f"[PROATIVO] Iniciando análise de '{document_name}'")

        # Importa aqui para evitar circular import
        from ..agents.orchestrator import AgenteOrquestrador
        orchestrator = AgenteOrquestrador()

        all_violations: List[ViolationFound] = []

        # Executa as perguntas proativas em paralelo
        tasks = [
            orchestrator.process(QueryRequest(
                query=q,
                document_ids=[document_id],
                language="pt-BR",
            ))
            for q in PROACTIVE_QUERIES
        ]

        try:
            responses = await asyncio.gather(*tasks, return_exceptions=True)
            for resp in responses:
                if isinstance(resp, Exception):
                    continue
                if not resp.rejected:
                    all_violations.extend(resp.violations_found)
        except Exception as e:
            logger.warning(f"[PROATIVO] Erro na análise: {e}")

        # Deduplica violações por referência de cláusula
        seen_refs = set()
        unique_violations = []
        for v in all_violations:
            key = v.clause_reference.strip().lower()[:50]
            if key not in seen_refs:
                seen_refs.add(key)
                unique_violations.append(v)

        # Determina nível de risco geral
        if any(v.severity == RiskLevel.HIGH for v in unique_violations):
            risk = RiskLevel.HIGH
        elif any(v.severity == RiskLevel.MEDIUM for v in unique_violations):
            risk = RiskLevel.MEDIUM
        elif unique_violations:
            risk = RiskLevel.LOW
        else:
            risk = RiskLevel.NONE

        alert = ProactiveAlert(
            alert_id=str(uuid.uuid4()),
            document_id=document_id,
            document_name=document_name,
            violations_count=len(unique_violations),
            risk_level=risk,
            violations=unique_violations[:10],  # Máx 10 por alerta
            created_at=datetime.now(timezone.utc),
            status="new",
        )

        logger.info(
            f"[PROATIVO] '{document_name}': "
            f"{len(unique_violations)} violações · risco {risk.value}"
        )
        return alert

    def _empty_alert(self, document_id: str, document_name: str) -> ProactiveAlert:
        return ProactiveAlert(
            alert_id=str(uuid.uuid4()),
            document_id=document_id,
            document_name=document_name,
            violations_count=0,
            risk_level=RiskLevel.NONE,
            violations=[],
            created_at=datetime.now(timezone.utc),
            status="skipped",
        )
