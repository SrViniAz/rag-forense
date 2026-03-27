import logging
logger = logging.getLogger(__name__)
"""
Search Service — RAG Forense v2.1 — busca híbrida por índice de agente

Melhorias v2.1:
- Deduplicação por seção (document_id + page + section), não apenas chunk_id
- MMR (Maximal Marginal Relevance): balanceia relevância com diversidade de fonte
- Score normalizado: mantém fallback 0.5 apenas quando score é 0 (sem busca)
- MIN_REF_SLOTS mantido: garante representação mínima de docs de referência
"""
import uuid
from typing import List, Optional
from azure.search.documents.aio import SearchClient
from azure.search.documents.indexes.aio import SearchIndexClient
from azure.search.documents.indexes.models import (
    SearchIndex, SearchField, SearchFieldDataType, SimpleField,
    SearchableField, VectorSearch, HnswAlgorithmConfiguration,
    VectorSearchProfile,
)
from azure.search.documents.models import VectorizedQuery
from azure.core.credentials import AzureKeyCredential
from openai import AsyncAzureOpenAI
from ..config import get_settings

settings = get_settings()
openai_client = AsyncAzureOpenAI(
    azure_endpoint=settings.AZURE_OPENAI_ENDPOINT,
    api_key=settings.AZURE_OPENAI_API_KEY,
    api_version=settings.AZURE_OPENAI_API_VERSION,
)

ALL_INDEXES = [
    settings.AZURE_SEARCH_INDEX_JURIDICO,
    settings.AZURE_SEARCH_INDEX_FINANCEIRO,
    settings.AZURE_SEARCH_INDEX_COMPLIANCE,
    settings.AZURE_SEARCH_INDEX_SAUDE,
    settings.AZURE_SEARCH_INDEX_CONTRATOS_EXTERNOS,
]


class SearchResult:
    def __init__(self, chunk: dict, score: float):
        self.chunk_id = chunk.get("chunk_id", "")
        self.document_id = chunk.get("document_id", "")
        self.document_name = chunk.get("document_name", "")
        self.document_type = chunk.get("document_type", "policy")
        self.text = chunk.get("text", "")
        self.page_number = chunk.get("page_number", 1)
        self.section = chunk.get("section", "")
        self.score = score


class SearchService:
    def __init__(self):
        self.credential = AzureKeyCredential(settings.AZURE_SEARCH_API_KEY)
        self.index_client = SearchIndexClient(
            endpoint=settings.AZURE_SEARCH_ENDPOINT,
            credential=self.credential,
            api_version="2024-07-01",
        )

    def _client(self, index_name: str) -> SearchClient:
        return SearchClient(
            endpoint=settings.AZURE_SEARCH_ENDPOINT,
            index_name=index_name,
            credential=self.credential,
            api_version="2024-07-01",
        )

    async def ensure_indexes_exist(self):
        for idx in ALL_INDEXES:
            try:
                await self._create_if_missing(idx)
            except Exception as e:
                logger.warning(f"⚠️ Índice {idx}: {e}")

    async def _create_if_missing(self, index_name: str):
        try:
            await self.index_client.get_index(index_name)
            return
        except Exception:
            pass
        try:
            fields = [
                SimpleField(name="chunk_id", type=SearchFieldDataType.String, key=True),
                SimpleField(name="document_id", type=SearchFieldDataType.String, filterable=True),
                SearchableField(name="document_name", type=SearchFieldDataType.String),
                SimpleField(name="document_type", type=SearchFieldDataType.String, filterable=True),
                SearchableField(name="text", type=SearchFieldDataType.String),
                SimpleField(name="page_number", type=SearchFieldDataType.Int32, filterable=True),
                SearchableField(name="section", type=SearchFieldDataType.String),
                SimpleField(name="section_level", type=SearchFieldDataType.Int32, filterable=True),
                SimpleField(name="char_start", type=SearchFieldDataType.Int64),
                SimpleField(name="char_end", type=SearchFieldDataType.Int64),
                SearchField(
                    name="embedding",
                    type=SearchFieldDataType.Collection(SearchFieldDataType.Single),
                    searchable=True, vector_search_dimensions=3072,
                    vector_search_profile_name="hnsw-profile",
                ),
            ]
            vs = VectorSearch(
                algorithms=[HnswAlgorithmConfiguration(name="hnsw-algo")],
                profiles=[VectorSearchProfile(name="hnsw-profile", algorithm_configuration_name="hnsw-algo")],
            )
            idx = SearchIndex(name=index_name, fields=fields, vector_search=vs)
            await self.index_client.create_index(idx)
            logger.info(f"✅ Índice criado: {index_name}")
        except Exception as e:
            logger.warning(f"⚠️ Não foi possível criar índice {index_name}: {e}")

    async def get_embedding(self, text: str) -> List[float]:
        resp = await openai_client.embeddings.create(
            model=settings.AZURE_OPENAI_DEPLOYMENT_EMBEDDING, input=text[:8000]
        )
        return resp.data[0].embedding

    async def index_chunks(self, chunks: list, index_name: str):
        texts = [c.text for c in chunks]
        embeddings = []
        for i in range(0, len(texts), 16):
            resp = await openai_client.embeddings.create(
                model=settings.AZURE_OPENAI_DEPLOYMENT_EMBEDDING, input=texts[i:i+16]
            )
            embeddings.extend([d.embedding for d in resp.data])

        docs = [{
            "chunk_id": c.chunk_id, "document_id": c.document_id,
            "document_name": c.document_name, "document_type": c.document_type,
            "text": c.text, "page_number": c.page_number,
            "section": c.section or "", "section_level": c.section_level,
            "char_start": c.char_start, "char_end": c.char_end, "embedding": emb,
        } for c, emb in zip(chunks, embeddings)]

        async with self._client(index_name) as client:
            for i in range(0, len(docs), 100):
                await client.upload_documents(documents=docs[i:i+100])

    # ── MMR: Maximal Marginal Relevance ──────────────────────────────────────
    @staticmethod
    def _mmr_rerank(results: List[SearchResult], top_k: int = 8, lambda_: float = 0.65) -> List[SearchResult]:
        """
        Seleciona resultados balanceando relevância (score) com diversidade de fonte.
        Penaliza candidatos do mesmo documento já selecionado.

        lambda_ = 0.65: 65% peso para relevância, 35% para diversidade.
        Quanto maior lambda_, mais relevância; menor lambda_, mais diversidade.
        """
        if not results:
            return []
        if len(results) <= top_k:
            return results

        selected: List[SearchResult] = [results[0]]
        remaining: List[SearchResult] = list(results[1:])

        while remaining and len(selected) < top_k:
            best, best_score = None, -1.0
            for candidate in remaining:
                rel = candidate.score
                # Penalidade: se já selecionamos um chunk do mesmo documento
                same_doc_selected = any(
                    s.document_id == candidate.document_id for s in selected
                )
                # Penalidade extra se mesma página/seção já selecionada
                same_section_selected = any(
                    s.document_id == candidate.document_id
                    and s.page_number == candidate.page_number
                    and s.section == candidate.section
                    for s in selected
                )
                redundancy = 0.6 if same_doc_selected else 0.0
                if same_section_selected:
                    redundancy = 1.0  # bloqueia seção duplicada
                mmr_score = lambda_ * rel - (1 - lambda_) * redundancy
                if mmr_score > best_score:
                    best, best_score = candidate, mmr_score
            if best:
                selected.append(best)
                remaining.remove(best)

        return selected

    async def hybrid_search(
        self, query: str, index_names: List[str],
        document_ids: Optional[List[str]] = None, top_k: int = 8,
    ) -> List[SearchResult]:
        """
        Busca híbrida (keyword + vector) com:
        1. Slots mínimos garantidos para índices de referência (MIN_REF_SLOTS)
        2. Deduplicação por seção (document_id + page + section)
        3. MMR reranking para maximizar diversidade de fontes
        """
        cfg = settings
        CONTRATOS_EXT = cfg.AZURE_SEARCH_INDEX_CONTRATOS_EXTERNOS
        MIN_REF_SLOTS = 3
        fetch_per_index = max(top_k + 4, 12)

        embedding = await self.get_embedding(query)

        ref_indices = [idx for idx in index_names if idx != CONTRATOS_EXT]
        ext_indices = [idx for idx in index_names if idx == CONTRATOS_EXT]

        async def fetch_index(index_name: str) -> List[SearchResult]:
            try:
                async with self._client(index_name) as client:
                    vq = VectorizedQuery(
                        vector=embedding,
                        k_nearest_neighbors=fetch_per_index,
                        fields="embedding"
                    )
                    filt = None
                    if document_ids:
                        filt = "(" + " or ".join([f"document_id eq '{d}'" for d in document_ids]) + ")"

                    results = await client.search(
                        search_text=query, vector_queries=[vq],
                        filter=filt, top=fetch_per_index,
                        select=["chunk_id", "document_id", "document_name",
                                "document_type", "text", "page_number", "section"],
                    )
                    out = []
                    async for r in results:
                        raw_score = r.get("@search.score", 0.0) or 0.0
                        # Fallback apenas quando o Azure retorna 0 (sem resultado real)
                        if raw_score == 0.0:
                            raw_score = 0.01
                        out.append(SearchResult(dict(r), float(raw_score)))
                    return out
            except Exception as e:
                logger.warning(f"fetch_index({index_name}): {e}")
                return []

        import asyncio as _aio
        fetched = await _aio.gather(*[fetch_index(idx) for idx in index_names])

        ref_results: List[SearchResult] = []
        ext_results: List[SearchResult] = []
        for idx, results in zip(index_names, fetched):
            if idx == CONTRATOS_EXT:
                ext_results.extend(results)
            else:
                ref_results.extend(results)

        # Deduplicação por chunk_id (remove duplicatas exatas)
        def dedup_by_chunk(lst: List[SearchResult]) -> List[SearchResult]:
            seen: dict = {}
            for r in lst:
                if r.chunk_id not in seen or r.score > seen[r.chunk_id].score:
                    seen[r.chunk_id] = r
            return sorted(seen.values(), key=lambda x: x.score, reverse=True)

        # Deduplicação por seção (remove chunks diferentes do mesmo parágrafo)
        def dedup_by_section(lst: List[SearchResult]) -> List[SearchResult]:
            seen: dict = {}
            for r in lst:
                key = (r.document_id, r.page_number, r.section or "")
                if key not in seen or r.score > seen[key].score:
                    seen[key] = r
            return sorted(seen.values(), key=lambda x: x.score, reverse=True)

        ref_dedup = dedup_by_section(dedup_by_chunk(ref_results))
        ext_dedup = dedup_by_section(dedup_by_chunk(ext_results))

        # Slot allocation: garante MIN_REF_SLOTS de referência
        final: List[SearchResult] = []
        seen_ids: set = set()

        for r in ref_dedup[:MIN_REF_SLOTS]:
            if r.chunk_id not in seen_ids:
                final.append(r)
                seen_ids.add(r.chunk_id)

        remaining_slots = top_k - len(final)
        combined = sorted(ref_dedup[MIN_REF_SLOTS:] + ext_dedup,
                          key=lambda x: x.score, reverse=True)
        for r in combined:
            if remaining_slots <= 0:
                break
            if r.chunk_id not in seen_ids:
                final.append(r)
                seen_ids.add(r.chunk_id)
                remaining_slots -= 1

        # MMR reranking no resultado final para maximizar diversidade
        final_mmr = self._mmr_rerank(final, top_k=top_k)

        logger.debug(
            f"hybrid_search: ref={len(ref_dedup)} ext={len(ext_dedup)} "
            f"final_pre_mmr={len(final)} final_mmr={len(final_mmr)}"
        )

        return final_mmr

    async def list_documents(self, index_name: str) -> list:
        try:
            async with self._client(index_name) as client:
                results = await client.search(
                    search_text="*",
                    select=["document_id", "document_name", "document_type"],
                    top=1000,
                )
                seen = {}
                async for r in results:
                    did = r.get("document_id")
                    if did and did not in seen:
                        seen[did] = {
                            "document_id": did,
                            "document_name": r.get("document_name", ""),
                            "document_type": r.get("document_type", ""),
                        }
            return list(seen.values())
        except Exception as e:
            logger.warning(f"list_documents error on {index_name}: {e}")
            return []

    async def delete_document(self, document_id: str, index_name: str):
        async with self._client(index_name) as client:
            results = await client.search(
                search_text="*", filter=f"document_id eq '{document_id}'",
                select=["chunk_id"], top=1000,
            )
            ids = []
            async for r in results:
                ids.append({"chunk_id": r["chunk_id"]})
            if ids:
                await client.delete_documents(documents=ids)
