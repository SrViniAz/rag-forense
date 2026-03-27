#!/usr/bin/env python3
"""
RAG Forense v2.1 — Ingestão de Políticas com Chunking Semântico

Melhorias v2.1:
- semantic_chunk(): divide por seção/título em vez de tamanho fixo
- elimina duplicação de chunks sobrepostos no AI Search
- Pre-warm do cache semântico com as 5 queries de demo (--prewarm)
- Relatório de ingestão com contagem por índice
"""
import asyncio, re, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))

from app.config import get_settings
from app.services.search_service import SearchService
from app.services.document_service import DocumentChunk

settings = get_settings()

POLICIES = [
    {
        "file":          "data/sample/policies/politica_juridica.txt",
        "document_id":   "pol-jur-002",
        "document_name": "Política Jurídica e Gestão de Contratos — PJC-002",
        "document_type": "policy",
        "index":         settings.AZURE_SEARCH_INDEX_JURIDICO,
        "agent":         "AGENT-JUR",
    },
    {
        "file":          "data/sample/policies/politica_financeira.txt",
        "document_id":   "pol-fin-001",
        "document_name": "Política Financeira Corporativa — PFC-001",
        "document_type": "policy",
        "index":         settings.AZURE_SEARCH_INDEX_FINANCEIRO,
        "agent":         "AGENT-FIN",
    },
    {
        "file":          "data/sample/policies/politica_compliance.txt",
        "document_id":   "pol-com-003",
        "document_name": "Política de Compliance, Ética e Conformidade — PCE-003",
        "document_type": "policy",
        "index":         settings.AZURE_SEARCH_INDEX_COMPLIANCE,
        "agent":         "AGENT-COM",
    },
    {
        "file":          "data/sample/policies/politica_saude.txt",
        "document_id":   "pol-sau-004",
        "document_name": "Política de Saúde, Segurança e Bem-Estar — PSSB-004",
        "document_type": "policy",
        "index":         settings.AZURE_SEARCH_INDEX_SAUDE,
        "agent":         "AGENT-SAU",
    },
    {
        "file":          "data/sample/policies/manual_orquestrador.txt",
        "document_id":   "pol-orc-000",
        "document_name": "Manual de Governança de Agentes — MGA-000",
        "document_type": "policy",
        "index":         settings.AZURE_SEARCH_INDEX_COMPLIANCE,
        "agent":         "AGENT-ORC",
    },
]

DEMO_QUERIES = [
    "O contrato com a AçoForte prevê pagamento antecipado de 35% do valor total na assinatura. Nossa política financeira autoriza no máximo 20% de mobilização. Qual o valor em excesso e quais medidas devemos tomar antes de assinar?",
    "Um contrato de fundações no valor de R$ 1,2 milhão foi assinado pelo diretor de operações sem envolver o CEO e o Conselho de Administração. Quais as implicações jurídicas e o que precisa ser regularizado?",
    "Um operário da AçoForte fraturou a clavícula ao cair de uma escada sem corrimão no 3º pavimento. O trabalhador não estava usando cinto de segurança. Quais são nossas obrigações legais imediatas e qual é nossa responsabilidade como contratante?",
    "Um gerente de obras recebeu ingressos para a Copa do Brasil (valor estimado R$ 1.200,00) de um fornecedor com quem estamos em processo de renovação de contrato. Isso viola a política anticorrupção? O que deve ser feito?",
    "A AçoForte está com 90 dias de atraso na entrega da estrutura metálica, cobrou reajuste pelo INCC sem autorização, não apresentou as certidões na última medição, e um acidente com afastamento ocorreu em seu canteiro sem notificação. Faça uma análise completa das violações e recomendações.",
]

_SECTION_PATTERN = re.compile(
    r'^(?:'
    r'\d+[\.\d]*\s+[A-ZÁÉÍÓÚÂÊÎÔÛÃÕ]'
    r'|CLÁUSULA\s+\d+'
    r'|CAPÍTULO\s+\d+'
    r'|ARTIGO\s+\d+'
    r'|[A-ZÁÉÍÓÚÂÊÎÔÛÃÕ][A-ZÁÉÍÓÚÂÊÎÔÛÃÕ\s]{4,}'
    r')',
    re.MULTILINE,
)


def semantic_chunk(text: str, max_chars: int = 1200) -> list:
    """
    Divide por seção/título do documento.
    Cada seção vira um chunk; seções longas são sub-divididas por parágrafo
    mantendo sempre o cabeçalho da seção para contexto.
    """
    splits = [m.start() for m in _SECTION_PATTERN.finditer(text)]
    splits = [0] + splits + [len(text)]

    raw_sections = []
    for i in range(len(splits) - 1):
        body = text[splits[i]:splits[i+1]].strip()
        if not body:
            continue
        title = next((l.strip() for l in body.splitlines() if l.strip()), "")
        raw_sections.append({"text": body, "title": title})

    chunks = []
    for sec in raw_sections:
        body = sec["text"]
        title = sec["title"]
        if len(body) <= max_chars:
            chunks.append({"text": body, "section": title[:120], "section_level": 1})
        else:
            paras = [p.strip() for p in body.split("\n\n") if p.strip()]
            current = [title]
            cur_len = len(title)
            for para in paras:
                if para == title:
                    continue
                if cur_len + len(para) + 2 > max_chars and len(current) > 1:
                    chunks.append({"text": "\n\n".join(current), "section": title[:120], "section_level": 2})
                    current = [title, para]
                    cur_len = len(title) + len(para)
                else:
                    current.append(para)
                    cur_len += len(para) + 2
            if len(current) > 1:
                chunks.append({"text": "\n\n".join(current), "section": title[:120], "section_level": 2})

    return chunks if chunks else [{"text": text, "section": "", "section_level": 0}]


def build_chunks(text, document_id, document_name, document_type, page_size=3000):
    raw = semantic_chunk(text)
    result, offset = [], 0
    for i, c in enumerate(raw):
        t = c["text"]
        result.append(DocumentChunk(
            chunk_id=f"{document_id}-chunk-{i:04d}",
            document_id=document_id, document_name=document_name,
            document_type=document_type, text=t,
            page_number=max(1, (offset // page_size) + 1),
            section=c.get("section", ""), section_level=c.get("section_level", 1),
            char_start=offset, char_end=offset + len(t),
        ))
        offset += len(t)
    return result, max(1, offset // page_size + 1)


async def prewarm_cache():
    from app.agents.orchestrator import AgenteOrquestrador
    from app.models.schemas import QueryRequest
    from app.services.cache_service import SemanticCacheService
    cache_svc = SemanticCacheService()
    orc = AgenteOrquestrador()
    print("\n🔥 Pre-warming cache com as 5 queries de demo...")
    for i, query in enumerate(DEMO_QUERIES, 1):
        print(f"  [{i}/5] {query[:60]}...")
        try:
            resp = await orc.process(QueryRequest(query=query))
            await cache_svc.set(query, resp.model_dump(mode="json"))
            print(f"       ✓ Confiança: {int(resp.metrics.confidence_score*100)}% "
                  f"· {len(resp.violations_found)} violações · {resp.metrics.latency_ms}ms")
        except Exception as e:
            print(f"       ⚠️  {e}")


async def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--prewarm",      action="store_true", help="Pre-warm do cache após ingestão")
    parser.add_argument("--only-prewarm", action="store_true", help="Apenas pre-warm")
    args = parser.parse_args()

    base = Path(__file__).parent.parent
    search = SearchService()

    print("\n🤖 RAG Forense v2.1 — Ingestão com Chunking Semântico")
    print("=" * 60)

    if not args.only_prewarm:
        await search.ensure_indexes_exist()
        print("✓ Índices AI Search verificados\n")
        total, index_stats = 0, {}
        for p in POLICIES:
            fpath = base / p["file"]
            if not fpath.exists():
                print(f"  ⚠️  Não encontrado: {fpath}"); continue
            text = fpath.read_text(encoding="utf-8")
            chunks, pages = build_chunks(text, p["document_id"], p["document_name"], p["document_type"])
            if not chunks:
                print(f"  ⚠️  Sem chunks: {p['document_name']}"); continue
            await search.index_chunks(chunks, p["index"])
            index_stats[p["index"]] = index_stats.get(p["index"], 0) + len(chunks)
            print(f"  ✓ {p['agent']:<12} → {p['document_name']}: {len(chunks)} chunks")
            total += len(chunks)
        print(f"\n✅ {total} chunks indexados")
        print("\n   Por índice:")
        for idx, n in index_stats.items():
            print(f"   · {idx.replace('rag-forense-',''):<25} {n} chunks")

    if args.prewarm or args.only_prewarm:
        if not settings.SEMANTIC_CACHE_ENABLED:
            print("\n⚠️  SEMANTIC_CACHE_ENABLED=false — pre-warm ignorado")
        else:
            await prewarm_cache()
            print("\n✅ Cache pre-warm concluído — queries de demo serão servidas em < 2s")

    print("\n💬 Uso:")
    print("  python ingest_policies.py              # apenas indexar")
    print("  python ingest_policies.py --prewarm    # indexar + pre-warm cache")
    print("  python ingest_policies.py --only-prewarm  # apenas pre-warm")


if __name__ == "__main__":
    asyncio.run(main())
