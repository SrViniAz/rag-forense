"""
Cache Semântico — RAG Forense v2.1
Armazena respostas no Cosmos DB indexadas pelo embedding da query.
Queries semanticamente similares (>= threshold) são servidas do cache.

Benefícios:
- Elimina latência de 60-80s em queries repetidas ou similares
- Reduz custo de chamadas LLM em demos e produção
- Auditável: cada cache hit é rastreado com o ID do item original
"""
import json, uuid, logging
from datetime import datetime, timedelta, timezone
from typing import Optional
import numpy as np
from ..config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()


class SemanticCacheService:
    """
    Cache semântico com TTL configurável.
    Busca as N queries mais recentes e compara embeddings por similaridade coseno.
    """
    LOOKUP_LIMIT = 100  # Máximo de entradas recentes a verificar

    async def get(self, query: str) -> Optional[dict]:
        """
        Verifica se existe uma resposta em cache semanticamente similar à query.
        Retorna o dict da QueryResponse ou None (cache miss).
        """
        if not settings.SEMANTIC_CACHE_ENABLED:
            return None

        try:
            from ..services.search_service import SearchService
            search_svc = SearchService()
            query_emb = await search_svc.get_embedding(query)

            cosmos_client = await self._get_cosmos_client()
            if not cosmos_client:
                return None

            now_iso = datetime.now(timezone.utc).isoformat()
            query_text = (
                "SELECT * FROM c WHERE c.expires_at > @now "
                "ORDER BY c._ts DESC OFFSET 0 LIMIT @limit"
            )
            params = [
                {"name": "@now", "value": now_iso},
                {"name": "@limit", "value": self.LOOKUP_LIMIT},
            ]

            container = cosmos_client.get_database_client(settings.AZURE_COSMOS_DATABASE) \
                                     .get_container_client(settings.AZURE_COSMOS_CONTAINER_CACHE)

            items = []
            async for item in container.query_items(query=query_text, parameters=params):
                items.append(item)

            best_sim, best_item = 0.0, None
            for item in items:
                emb = item.get("query_embedding")
                if not emb:
                    continue
                sim = self._cosine_similarity(query_emb, emb)
                if sim > best_sim:
                    best_sim, best_item = sim, item

            if best_item and best_sim >= settings.SEMANTIC_CACHE_SIMILARITY_THRESHOLD:
                logger.info(
                    f"Cache HIT (sim={best_sim:.3f}) "
                    f"para: {query[:60]}... → original: {best_item.get('original_query', '')[:60]}..."
                )
                return best_item.get("response")

        except Exception as e:
            logger.warning(f"SemanticCacheService.get erro: {e}")

        return None

    async def set(self, query: str, response: dict) -> None:
        """Grava a resposta no cache com embedding da query e TTL configurado."""
        if not settings.SEMANTIC_CACHE_ENABLED:
            return

        try:
            from ..services.search_service import SearchService
            search_svc = SearchService()
            query_emb = await search_svc.get_embedding(query)

            cosmos_client = await self._get_cosmos_client()
            if not cosmos_client:
                return

            expires_at = (
                datetime.now(timezone.utc)
                + timedelta(hours=settings.SEMANTIC_CACHE_TTL_HOURS)
            ).isoformat()

            # Remove embedding da response para não duplicar armazenamento
            response_clean = {k: v for k, v in response.items() if k != "query_embedding"}

            doc = {
                "id": str(uuid.uuid4()),
                "original_query": query,
                "query_embedding": query_emb,
                "response": response_clean,
                "expires_at": expires_at,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "similarity_threshold": settings.SEMANTIC_CACHE_SIMILARITY_THRESHOLD,
            }

            container = cosmos_client.get_database_client(settings.AZURE_COSMOS_DATABASE) \
                                     .get_container_client(settings.AZURE_COSMOS_CONTAINER_CACHE)
            await container.create_item(body=doc)
            logger.info(f"Cache SET para: {query[:60]}... (TTL {settings.SEMANTIC_CACHE_TTL_HOURS}h)")

        except Exception as e:
            logger.warning(f"SemanticCacheService.set erro: {e}")

    async def invalidate_all(self) -> int:
        """Remove todas as entradas do cache. Útil após reindexação de documentos."""
        count = 0
        try:
            cosmos_client = await self._get_cosmos_client()
            if not cosmos_client:
                return 0
            container = cosmos_client.get_database_client(settings.AZURE_COSMOS_DATABASE) \
                                     .get_container_client(settings.AZURE_COSMOS_CONTAINER_CACHE)
            async for item in container.read_all_items():
                await container.delete_item(item["id"], partition_key=item["id"])
                count += 1
        except Exception as e:
            logger.warning(f"Cache invalidate_all erro: {e}")
        return count

    # ── Helpers ───────────────────────────────────────────────────────────────
    @staticmethod
    def _cosine_similarity(a: list, b: list) -> float:
        try:
            va = np.array(a, dtype=np.float32)
            vb = np.array(b, dtype=np.float32)
            denom = np.linalg.norm(va) * np.linalg.norm(vb)
            if denom == 0:
                return 0.0
            return float(np.dot(va, vb) / denom)
        except Exception:
            return 0.0

    @staticmethod
    async def _get_cosmos_client():
        """Retorna cliente Cosmos DB assíncrono, ou None se não configurado."""
        if not settings.AZURE_COSMOS_ENDPOINT or not settings.AZURE_COSMOS_KEY:
            return None
        try:
            from azure.cosmos.aio import CosmosClient
            return CosmosClient(
                url=settings.AZURE_COSMOS_ENDPOINT,
                credential=settings.AZURE_COSMOS_KEY,
            )
        except Exception as e:
            logger.warning(f"Cosmos client init erro: {e}")
            return None
