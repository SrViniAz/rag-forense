"""Audit Service — RAG Forense v2 — Cosmos DB"""
import uuid
from datetime import datetime, timezone, timedelta
from typing import List, Optional
from ..config import get_settings
from ..models.schemas import QueryResponse, MetricsSummary, ProactiveAlert

settings = get_settings()


class AuditService:
    def __init__(self):
        try:
            from azure.cosmos.aio import CosmosClient
            self.client = CosmosClient(url=settings.AZURE_COSMOS_ENDPOINT, credential=settings.AZURE_COSMOS_KEY)
            self.available = bool(settings.AZURE_COSMOS_ENDPOINT and settings.AZURE_COSMOS_KEY)
            import logging
            logging.getLogger(__name__).info(f"Cosmos DB disponível: {self.available} — endpoint: {settings.AZURE_COSMOS_ENDPOINT[:40] if settings.AZURE_COSMOS_ENDPOINT else 'VAZIO'}")
        except Exception:
            self.available = False

    async def log_query(self, response: QueryResponse, session_id: Optional[str] = None):
        if not self.available:
            return
        doc = {
            "id": response.query_id,
            "query_id": response.query_id,
            "user_session": session_id,
            "query": response.query,
            "answer_summary": response.answer[:300],
            "violations_count": len(response.violations_found),
            "conflicts_count": len(response.conflicts_found),
            "confidence_score": response.metrics.confidence_score,
            "faithfulness_score": response.metrics.faithfulness_score,
            "hallucination_risk": str(response.metrics.hallucination_risk),
            "agents_activated": [a.value for a in response.metrics.agents_activated],
            "documents_consulted": list({f.document_name for f in response.source_fragments}),
            "safety_blocked": response.rejected,
            "rejection_reason": response.rejection_reason,
            "latency_ms": response.processing_time_ms,
            "timestamp": response.timestamp.isoformat(),
        }
        await self._upsert(settings.AZURE_COSMOS_CONTAINER_AUDIT, doc)

    async def log_metrics(self, response: QueryResponse):
        if not self.available:
            import logging
            logging.getLogger(__name__).warning("log_metrics: Cosmos não disponível")
            return
        import logging
        logging.getLogger(__name__).info(f"log_metrics: salvando query_id={response.query_id}")
        doc = {
            "id": response.query_id,
            "query_id": response.query_id,
            "confidence_score": response.metrics.confidence_score,
            "faithfulness_score": response.metrics.faithfulness_score,
            "context_relevance_score": response.metrics.context_relevance_score,
            "answer_relevance_score": response.metrics.answer_relevance_score,
            "hallucination_risk": str(response.metrics.hallucination_risk),
            "chunks_retrieved": response.metrics.chunks_retrieved,
            "violations_count": len(response.violations_found),
            "safety_blocked": response.rejected,
            "agents_activated": [a.value for a in response.metrics.agents_activated],
            "latency_ms": response.processing_time_ms,
            "timestamp": response.timestamp.isoformat(),
        }
        await self._upsert(settings.AZURE_COSMOS_CONTAINER_METRICS, doc)

    async def log_timeline(self, query_id: str, response: QueryResponse):
        """Persiste o Agent Timeline para o painel de transparência."""
        if not self.available:
            return
        doc = {
            "id": query_id,
            "query_id": query_id,
            "query_summary": response.query[:200],
            "timeline": [
                {
                    "agent": e.agent.value,
                    "event": e.event,
                    "started_at": e.started_at.isoformat(),
                    "ended_at": e.ended_at.isoformat() if e.ended_at else None,
                    "duration_ms": e.duration_ms,
                    "fragments_found": e.fragments_found,
                    "detail": e.detail,
                }
                for e in response.agent_timeline
            ],
            "agents_activated": [a.value for a in response.metrics.agents_activated],
            "total_ms": response.processing_time_ms,
            "timestamp": response.timestamp.isoformat(),
        }
        await self._upsert(settings.AZURE_COSMOS_CONTAINER_TIMELINE, doc)

    async def save_proactive_alert(self, alert: ProactiveAlert):
        # Salvar sempre — mesmo se 0 violações, para aparecer no painel
        if not self.available:
            import logging
            logging.getLogger(__name__).warning("Cosmos não disponível — alerta proativo não salvo")
            return
        doc = {
            "id": alert.alert_id,
            "query_id": alert.alert_id,   # ← PK real do container (/query_id) — Fix #1
            "alert_id": alert.alert_id,
            "document_id": alert.document_id,
            "document_name": alert.document_name,
            "violations_count": alert.violations_count,
            "risk_level": alert.risk_level.value,
            "violations": [
                {
                    "clause_reference": v.clause_reference,
                    "violation_description": v.violation_description,
                    "severity": v.severity.value,
                    "recommendation": v.recommendation,
                }
                for v in alert.violations
            ],
            "status": alert.status,
            "created_at": alert.created_at.isoformat(),
        }
        await self._upsert(settings.AZURE_COSMOS_CONTAINER_ALERTS, doc)

    async def get_audit_trail(self, limit: int = 50, offset: int = 0) -> List[dict]:
        if not self.available:
            return []
        return await self._query(
            settings.AZURE_COSMOS_CONTAINER_AUDIT,
            f"SELECT * FROM c ORDER BY c.timestamp DESC OFFSET {offset} LIMIT {limit}",
        )

    async def get_proactive_alerts(self, limit: int = 20) -> List[dict]:
        if not self.available:
            return []
        return await self._query(
            settings.AZURE_COSMOS_CONTAINER_ALERTS,
            f"SELECT * FROM c WHERE c.status = 'new' ORDER BY c.created_at DESC OFFSET 0 LIMIT {limit}",
        )

    async def get_metrics_summary(self) -> MetricsSummary:
        if not self.available:
            import logging
            logging.getLogger(__name__).warning("get_metrics_summary: Cosmos não disponível")
            return self._empty()
        try:
            import logging
            logging.getLogger(__name__).info("get_metrics_summary: consultando Cosmos DB")
            conf_data = await self._query(
                settings.AZURE_COSMOS_CONTAINER_METRICS,
                "SELECT c.confidence_score, c.latency_ms, c.violations_count FROM c",
            )
            agg = {}
            if conf_data:
                agg["total"] = len(conf_data)
                agg["avg_conf"] = sum(r.get("confidence_score", 0) or 0 for r in conf_data) / len(conf_data)
                agg["avg_lat"] = sum(r.get("latency_ms", 0) or 0 for r in conf_data) / len(conf_data)
                agg["total_viol"] = sum(int(r.get("violations_count", 0) or 0) for r in conf_data)
            else:
                agg = {"total": 0, "avg_conf": 0, "avg_lat": 0, "total_viol": 0}
            # agg já está construído corretamente acima

            rejected = await self._query(
                settings.AZURE_COSMOS_CONTAINER_METRICS,
                "SELECT c.id FROM c WHERE c.safety_blocked = true",
            )
            rejected_cnt = len(rejected)

            cutoff = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
            recent = await self._query(
                settings.AZURE_COSMOS_CONTAINER_METRICS,
                f"SELECT c.id FROM c WHERE c.timestamp >= '{cutoff}'",
            )
            recent_cnt = len(recent)

            alerts = await self._query(
                settings.AZURE_COSMOS_CONTAINER_ALERTS,
                "SELECT c.id FROM c",
            )
            alerts_cnt = len(alerts)

            total = agg.get("total", 0)
            return MetricsSummary(
                total_queries=total,
                avg_confidence=round(agg.get("avg_conf", 0) or 0, 3),
                avg_latency_ms=round(agg.get("avg_lat", 0) or 0, 1),
                rejection_rate=round(rejected_cnt / total, 3) if total else 0,
                violations_detected=int(agg.get("total_viol", 0) or 0),
                queries_last_24h=recent_cnt,
                proactive_alerts_total=alerts_cnt,
            )
        except Exception:
            return self._empty()

    async def ensure_containers(self):
        if not self.available:
            return
        try:
            from azure.cosmos.aio import CosmosClient
            async with self.client:
                db = await self.client.create_database_if_not_exists(settings.AZURE_COSMOS_DATABASE)
                for name in [
                    settings.AZURE_COSMOS_CONTAINER_AUDIT,
                    settings.AZURE_COSMOS_CONTAINER_METRICS,
                    settings.AZURE_COSMOS_CONTAINER_TIMELINE,
                    settings.AZURE_COSMOS_CONTAINER_ALERTS,
                    settings.AZURE_COSMOS_CONTAINER_DOCS,
                ]:
                    await db.create_container_if_not_exists(
                        id=name,
                        partition_key={"paths": ["/query_id"], "kind": "Hash"},
                    )
        except Exception:
            pass

    async def _upsert(self, container_name: str, doc: dict):
        try:
            from azure.cosmos.aio import CosmosClient
            async with CosmosClient(url=settings.AZURE_COSMOS_ENDPOINT, credential=settings.AZURE_COSMOS_KEY) as c:
                db = c.get_database_client(settings.AZURE_COSMOS_DATABASE)
                cont = db.get_container_client(container_name)
                await cont.upsert_item(doc)
                import logging
                logging.getLogger(__name__).debug(f"Cosmos upsert OK: {container_name} id={doc.get('id','?')}")
        except Exception as e:
            import logging
            logging.getLogger(__name__).warning(f"Cosmos upsert FALHOU: {container_name} — {e}")

    async def _query(self, container_name: str, query: str) -> List[dict]:
        try:
            from azure.cosmos.aio import CosmosClient
            items = []
            async with CosmosClient(url=settings.AZURE_COSMOS_ENDPOINT, credential=settings.AZURE_COSMOS_KEY) as c:
                db = c.get_database_client(settings.AZURE_COSMOS_DATABASE)
                cont = db.get_container_client(container_name)
                # Nota: cross-partition é habilitado automaticamente pelo SDK async
                async for item in cont.query_items(query=query):
                    items.append(item)
            return items
        except Exception as e:
            import logging
            logging.getLogger(__name__).warning(f"Cosmos query error: {e}")
            return []


    async def save_document_registry(self, doc: dict) -> None:
        """Persiste metadados de documento no Cosmos DB para listagem futura."""
        record = {
            "id": doc["document_id"],
            "query_id": doc["document_id"],   # partition key
            "document_id": doc["document_id"],
            "document_name": doc["document_name"],
            "document_type": doc["document_type"],
            "is_reference": doc.get("is_reference", True),
            "supplier_name": doc.get("supplier_name", ""),
            "pages_extracted": doc.get("pages_extracted", 0),
            "chunks_created": doc.get("chunks_created", 0),
            "index_name": doc.get("index_name", ""),
            "created_at": doc.get("created_at", ""),
        }
        await self._upsert(settings.AZURE_COSMOS_CONTAINER_DOCS, record)

    async def list_document_registry(self) -> dict:
        """Retorna todos os documentos registrados separados por is_reference."""
        items = await self._query(
            settings.AZURE_COSMOS_CONTAINER_DOCS,
            "SELECT * FROM c ORDER BY c.created_at DESC",
        )
        ref = [i for i in items if i.get("is_reference", True)]
        ext = [i for i in items if not i.get("is_reference", True)]
        return {"reference": ref, "external": ext}

    async def delete_document_registry(self, document_id: str) -> None:
        """Remove registro do documento do Cosmos DB."""
        try:
            from azure.cosmos.aio import CosmosClient
            async with CosmosClient(url=settings.AZURE_COSMOS_ENDPOINT, credential=settings.AZURE_COSMOS_KEY) as c:
                db = c.get_database_client(settings.AZURE_COSMOS_DATABASE)
                cont = db.get_container_client(settings.AZURE_COSMOS_CONTAINER_DOCS)
                await cont.delete_item(item=document_id, partition_key=document_id)
        except Exception as e:
            import logging
            logging.getLogger(__name__).warning(f"delete_document_registry: {e}")

    async def clear_container(self, container_name: str) -> int:
        """Apaga todos os documentos de um container. Retorna quantidade removida."""
        if not self.available:
            return 0
        try:
            from azure.cosmos.aio import CosmosClient
            # Busca id + todos os campos possíveis de partition key
            items = []
            async with CosmosClient(url=settings.AZURE_COSMOS_ENDPOINT, credential=settings.AZURE_COSMOS_KEY) as c:
                db = c.get_database_client(settings.AZURE_COSMOS_DATABASE)
                cont = db.get_container_client(container_name)
                async for item in cont.query_items(
                    query="SELECT c.id, c.query_id, c.alert_id, c.document_id FROM c"
                ):
                    items.append(item)
            deleted = 0
            async with CosmosClient(url=settings.AZURE_COSMOS_ENDPOINT, credential=settings.AZURE_COSMOS_KEY) as c:
                db = c.get_database_client(settings.AZURE_COSMOS_DATABASE)
                cont = db.get_container_client(container_name)
                for item in items:
                    try:
                        # Tenta cada campo possível como partition key
                        pk = (item.get("query_id")
                              or item.get("alert_id")
                              or item.get("document_id")
                              or item.get("id"))
                        await cont.delete_item(item=item["id"], partition_key=pk)
                        deleted += 1
                    except Exception as e:
                        import logging
                        logging.getLogger(__name__).warning(f"delete item failed: {e}")
            import logging
            logging.getLogger(__name__).info(f"clear_container: {deleted} docs removidos de {container_name}")
            return deleted
        except Exception as e:
            import logging
            logging.getLogger(__name__).warning(f"clear_container error: {e}")
            return 0

    async def clear_metrics(self) -> int:
        return await self.clear_container(settings.AZURE_COSMOS_CONTAINER_METRICS)

    async def clear_audit(self) -> int:
        return await self.clear_container(settings.AZURE_COSMOS_CONTAINER_AUDIT)

    async def clear_alerts(self) -> int:
        """Apaga todos os alertas proativos — busca documento completo para obter pk real."""
        if not self.available:
            return 0
        import logging
        log = logging.getLogger(__name__)
        try:
            from azure.cosmos.aio import CosmosClient
            items = []
            async with CosmosClient(url=settings.AZURE_COSMOS_ENDPOINT, credential=settings.AZURE_COSMOS_KEY) as cl:
                db = cl.get_database_client(settings.AZURE_COSMOS_DATABASE)
                cont = db.get_container_client(settings.AZURE_COSMOS_CONTAINER_ALERTS)
                # Busca documento completo para ter acesso à partition key real
                async for item in cont.query_items(query="SELECT * FROM c"):
                    items.append(item)
            log.info(f"clear_alerts: encontrados {len(items)} alertas para deletar")
            if items:
                log.info(f"clear_alerts: exemplo de item keys: {list(items[0].keys())}")
            deleted = 0
            async with CosmosClient(url=settings.AZURE_COSMOS_ENDPOINT, credential=settings.AZURE_COSMOS_KEY) as cl:
                db = cl.get_database_client(settings.AZURE_COSMOS_DATABASE)
                cont = db.get_container_client(settings.AZURE_COSMOS_CONTAINER_ALERTS)
                # NonePartitionKeyValue representa PK=null no Cosmos SDK
                # (diferente de Python None, que significa "não especificado")
                from azure.cosmos.partition_key import NonePartitionKeyValue

                for item in items:
                    doc_id = item["id"]
                    # Candidatos de partition key em ordem de probabilidade:
                    # 1. query_id  → PK real do container (criado por ensure_containers)
                    # 2. alert_id  → fallback por nome
                    # 3. document_id → fallback por nome
                    # 4. id          → fallback por nome
                    # 5. NonePartitionKeyValue → docs salvos ANTES do Fix #1 (sem query_id)
                    #    Atenção: NonePartitionKeyValue ≠ None do Python — é o sentinel
                    #    correto do SDK para PK armazenada como null no Cosmos DB.
                    pk_candidates = []
                    tried_vals: list = []
                    for pk_field in ["query_id", "alert_id", "document_id", "id"]:
                        v = item.get(pk_field)
                        if v is not None and v not in tried_vals:
                            tried_vals.append(v)
                            pk_candidates.append((pk_field, v))
                    # Sentinel do SDK para valor null — cobre docs legados
                    pk_candidates.append(("NonePartitionKeyValue", NonePartitionKeyValue))

                    success = False
                    for pk_label, pk_val in pk_candidates:
                        try:
                            await cont.delete_item(item=doc_id, partition_key=pk_val)
                            deleted += 1
                            log.info(f"clear_alerts: deletado {doc_id} com pk={pk_label}:{pk_val}")
                            success = True
                            break
                        except Exception as e:
                            log.warning(f"clear_alerts: falhou pk={pk_label}:{pk_val} → {e}")
                    if not success:
                        log.error(f"clear_alerts: não conseguiu deletar {doc_id} — todos os candidatos falharam")
            log.info(f"clear_alerts: {deleted}/{len(items)} alertas removidos")
            return deleted
        except Exception as e:
            log.warning(f"clear_alerts error geral: {e}", exc_info=True)
            return 0

    async def clear_all(self) -> dict:
        m = await self.clear_metrics()
        a = await self.clear_audit()
        al = await self.clear_alerts()
        return {"metrics": m, "audit": a, "alerts": al}

    def _empty(self) -> MetricsSummary:
        return MetricsSummary(
            total_queries=0, avg_confidence=0.0, avg_latency_ms=0.0,
            rejection_rate=0.0, violations_detected=0,
            queries_last_24h=0, proactive_alerts_total=0,
        )
