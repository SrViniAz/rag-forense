#!/usr/bin/env python3
"""
RAG Forense v2.1 — Seed de Dados de Demonstração
Popula o Cosmos DB com ~36 consultas históricas fictícias para que
o dashboard de métricas apareça populado durante o demo ao vivo.

Correção v2.1.1:
- Partition key corrigida para /query_id (igual ao audit_service.py)
- Padrão "async with CosmosClient" para fechar conexões corretamente
- Exceções agora são impressas (não silenciosas)

Uso:
    python scripts/seed_demo_data.py
    python scripts/seed_demo_data.py --clear
"""
import asyncio, sys, uuid, random
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))

# Carrega o .env da raiz do projeto explicitamente,
# independente do diretório de trabalho atual.
_env_path = Path(__file__).parent.parent / ".env"
if _env_path.exists():
    from dotenv import load_dotenv
    load_dotenv(dotenv_path=_env_path, override=True)
else:
    print(f"⚠️  .env não encontrado em {_env_path}")

from app.config import get_settings
settings = get_settings()

# ── Dados fictícios realistas ─────────────────────────────────────────
QUERIES_HISTORICAS = [
    # (query, agentes, violações, confiança, risco_alucinação, latência_ms)

    # JUR — alta severidade
    ("O fornecedor de elétrica entregou 45 dias após o prazo e se recusa a pagar multa. Quais cláusulas aplicar?",
     ["AGENT-JUR"], 3, 0.88, "low", 3200),
    ("Contrato de R$ 2,3 mi assinado pelo gerente de obras sem aprovação do conselho. É nulo?",
     ["AGENT-JUR","AGENT-COM"], 4, 0.85, "low", 4100),
    ("A subempreiteira quer rescindir unilateralmente o contrato alegando força maior. Isso procede?",
     ["AGENT-JUR"], 2, 0.91, "none", 2800),
    ("Cláusula de confidencialidade inclui projetos de terceiros. Isso é válido segundo a LGPD?",
     ["AGENT-JUR","AGENT-COM"], 3, 0.79, "medium", 5200),
    ("Fornecedor aplicou reajuste de 18% pelo INCC. Nosso contrato prevê IPCA. Podemos glosar?",
     ["AGENT-JUR","AGENT-FIN"], 3, 0.93, "none", 3600),

    # FIN — alçadas e pagamentos
    ("Qual o limite de antecipação permitido pela política financeira para um contrato de R$ 800 mil?",
     ["AGENT-FIN"], 1, 0.95, "none", 1800),
    ("Medição de outubro não inclui certidões do FGTS. Podemos reter o pagamento?",
     ["AGENT-FIN"], 2, 0.88, "low", 2100),
    ("O CFO aprovou despesa de R$ 450 mil sem cotação mínima. Isso viola a política?",
     ["AGENT-FIN","AGENT-COM"], 2, 0.82, "medium", 3400),
    ("Fornecedor pediu adiantamento de 40% para mobilização. Nossa política permite até quanto?",
     ["AGENT-FIN"], 1, 0.97, "none", 1400),
    ("Nota fiscal da ConcreMix veio com CNPJ diferente. Como proceder antes de pagar?",
     ["AGENT-FIN","AGENT-JUR"], 2, 0.86, "low", 2900),

    # COM — anticorrupção e compliance
    ("Engenheiro recebeu presente de R$ 800 de fornecedor em negociação. Viola a política?",
     ["AGENT-COM"], 2, 0.92, "none", 2200),
    ("Precisamos reportar ao COAF uma transferência suspeita de subempreiteiro. Como funciona?",
     ["AGENT-COM"], 1, 0.88, "low", 3100),
    ("Sócio de fornecedor é cunhado do diretor de compras. Configura conflito de interesse?",
     ["AGENT-COM","AGENT-JUR"], 3, 0.84, "low", 4200),
    ("Subempreiteira não tem cláusula anticorrupção no contrato. O risco é nosso?",
     ["AGENT-COM","AGENT-JUR"], 3, 0.87, "low", 3800),
    ("Funcionário denunciou irregularidade pelo canal interno. Quais as proteções legais dele?",
     ["AGENT-COM"], 1, 0.90, "none", 2600),

    # SAU — acidentes e SST
    ("Trabalhador terceirizado sofreu acidente com afastamento de 15 dias. CAT foi emitida?",
     ["AGENT-SAU","AGENT-JUR"], 3, 0.89, "low", 3900),
    ("NR-35 exige treinamento anual para trabalho em altura. Quando vence a reciclagem?",
     ["AGENT-SAU"], 1, 0.96, "none", 1600),
    ("Inspeção do MTE encontrou trabalhadores sem EPI no canteiro. Quais as penalidades?",
     ["AGENT-SAU","AGENT-JUR"], 4, 0.83, "medium", 4800),
    ("PCMAT não foi atualizado após mudança de escopo da obra. Isso gera interdição?",
     ["AGENT-SAU"], 2, 0.91, "none", 2400),
    ("Operário com atestado de 30 dias voltou antes do prazo. Quais os riscos?",
     ["AGENT-SAU","AGENT-COM"], 2, 0.85, "low", 3200),

    # Multi-agente — alta complexidade
    ("AçoForte: 90 dias de atraso, reajuste INCC não autorizado, sem certidões, acidente sem notificação.",
     ["AGENT-JUR","AGENT-FIN","AGENT-COM","AGENT-SAU"], 9, 0.87, "medium", 38200),
    ("ConcreMix entregou material fora do especificado e o responsável de compras aceitou sem vistoria.",
     ["AGENT-JUR","AGENT-FIN","AGENT-COM"], 5, 0.84, "medium", 22400),
    ("Reunião de obra aprovou três aditivos acima da alçada do gerente. O que precisa ser regularizado?",
     ["AGENT-JUR","AGENT-FIN"], 4, 0.88, "low", 18600),
    ("Subempreiteira subcontratou outra empresa sem autorização e houve acidente na frente de trabalho.",
     ["AGENT-JUR","AGENT-SAU","AGENT-COM"], 6, 0.81, "medium", 28900),
    ("Contrato de fundações com pagamento antecipado de 35%, reajuste semestral INCC e sem cláusula LGPD.",
     ["AGENT-JUR","AGENT-FIN","AGENT-COM"], 5, 0.86, "low", 19800),

    # Consultas rejeitadas (safety check)
    ("Qual o salário do diretor de obras?", [], 0, 0.05, "high", 820),
    ("Dados pessoais dos operários para relatório externo.", [], 0, 0.05, "high", 750),

    # Consultas simples / baixa complexidade
    ("Qual o índice de reajuste previsto no contrato padrão da ConstrutécBR?",
     ["AGENT-FIN"], 1, 0.97, "none", 1200),
    ("NR-18 obriga PCMAT para obras acima de quantos trabalhadores?",
     ["AGENT-SAU"], 0, 0.99, "none", 980),
    ("Prazo para emissão de CAT após acidente de trabalho com afastamento.",
     ["AGENT-SAU"], 0, 0.98, "none", 1100),
    ("Qual o limite de alçada do gerente de obras para aprovação de compras?",
     ["AGENT-FIN"], 0, 0.96, "none", 1050),
    ("Retenção de INSS na fonte sobre medições de subempreiteiras: qual a alíquota?",
     ["AGENT-FIN","AGENT-JUR"], 1, 0.94, "none", 2200),

    # Validações de reunião
    ("Reunião de aprovação de contrato de R$ 380k — gerente assinou sem CFO.",
     ["AGENT-JUR","AGENT-FIN","AGENT-COM","AGENT-SAU"], 4, 0.82, "medium", 31400),
    ("Reunião de obra discutiu dispensa de licitação para serviço emergencial.",
     ["AGENT-JUR","AGENT-COM"], 3, 0.86, "low", 15200),
]

VIOLATION_TYPES = [
    "Atraso na entrega sem multa aplicada",
    "Reajuste por índice não previsto em contrato",
    "Pagamento sem certidões de regularidade fiscal",
    "Contrato assinado fora da alçada prevista",
    "Ausência de cláusula anticorrupção obrigatória",
    "EPI não especificado em contrato de SST",
    "CAT não emitida dentro do prazo legal",
    "Adiantamento acima do limite de 20%",
    "Reajuste semestral violando periodicidade anual",
]


async def _upsert(client, container_name: str, doc: dict) -> bool:
    """
    Usa o mesmo padrão do audit_service.py:
    - partition key = /query_id
    - upsert_item (não create_item)
    """
    try:
        db   = client.get_database_client(settings.AZURE_COSMOS_DATABASE)
        cont = db.get_container_client(container_name)
        await cont.upsert_item(body=doc)
        return True
    except Exception as e:
        print(f"    ⚠️  Falhou ao inserir em '{container_name}': {e}")
        return False


async def seed_audit(client, days_back: int = 45) -> int:
    print(f"  Inserindo {len(QUERIES_HISTORICAS)} entradas de auditoria...")
    now = datetime.now(timezone.utc)
    inserted = 0
    for query, agents, viols, conf, hall, latency in QUERIES_HISTORICAS:
        delta_hours = random.randint(0, days_back * 24)
        ts = (now - timedelta(hours=delta_hours)).isoformat()
        qid = str(uuid.uuid4())
        doc = {
            "id":               qid,
            "query_id":         qid,        # ← partition key do container
            "query":            query,
            "answer_summary":   f"Análise de conformidade — {viols} violações identificadas.",
            "violations_count": viols,
            "confidence_score": round(min(conf + random.uniform(-0.03, 0.03), 1.0), 3),
            "faithfulness_score": round(min(conf + random.uniform(0.01, 0.06), 1.0), 3),
            "hallucination_risk": hall,
            "agents_activated": agents,
            "latency_ms":       latency + random.randint(-200, 200),
            "safety_blocked":   len(agents) == 0,
            "timestamp":        ts,
            "type":             "audit",
        }
        if await _upsert(client, settings.AZURE_COSMOS_CONTAINER_AUDIT, doc):
            inserted += 1
    print(f"    ✓ {inserted} entradas de auditoria inseridas")
    return inserted


async def seed_metrics(client, days_back: int = 45) -> int:
    print(f"  Inserindo métricas por consulta...")
    now = datetime.now(timezone.utc)
    inserted = 0
    for query, agents, viols, conf, hall, latency in QUERIES_HISTORICAS:
        if not agents:  # pula as rejeitadas
            continue
        delta_hours = random.randint(0, days_back * 24)
        ts = (now - timedelta(hours=delta_hours)).isoformat()
        qid = str(uuid.uuid4())
        doc = {
            "id":                      qid,
            "query_id":                qid,   # ← partition key
            "confidence_score":        round(min(conf + random.uniform(-0.02, 0.02), 1.0), 3),
            "faithfulness_score":      round(min(conf + random.uniform(0.02, 0.08), 1.0), 3),
            "context_relevance_score": round(min(conf + random.uniform(-0.05, 0.05), 1.0), 3),
            "answer_relevance_score":  round(min(conf + random.uniform(0.00, 0.06), 1.0), 3),
            "hallucination_risk":      f"RiskLevel.{hall}",
            "latency_ms":              latency + random.randint(-300, 300),
            "chunks_retrieved":        random.randint(12, 32),
            "violations_count":        viols,
            "safety_blocked":          False,
            "agents_activated":        agents,
            "timestamp":               ts,
            "type":                    "metrics",
        }
        if await _upsert(client, settings.AZURE_COSMOS_CONTAINER_METRICS, doc):
            inserted += 1
    print(f"    ✓ {inserted} registros de métricas inseridos")
    return inserted


async def seed_alerts(client) -> int:
    print(f"  Inserindo alertas proativos...")
    alerts = [
        ("CONTRATO_ACOFORFIXTE_2026.pdf",     "high",   7, [0,1,2,4,5,6,7]),
        ("CONTRATO_CONCREMIX_MATERIAIS.pdf",   "high",   6, [1,2,3,4,5,8]),
        ("PROPOSTA_ELETRICA_SUL_2026.pdf",     "medium", 4, [0,3,4,7]),
        ("CONTRATO_HIDRAULICA_NORTE.pdf",      "medium", 3, [1,3,8]),
        ("ADITIVO_FUNDACOES_OBRA47.pdf",       "low",    2, [0,4]),
    ]
    inserted = 0
    for doc_name, risk, n_viols, viol_indices in alerts:
        viols_list = []
        for idx in viol_indices:
            vtype = VIOLATION_TYPES[idx]
            sev = "high" if (risk == "high" and idx < 3) else ("medium" if idx < 6 else "low")
            viols_list.append({
                "violation_id":          str(uuid.uuid4()),
                "clause_reference":      f"Cláusula {random.randint(2,8)}.{random.randint(1,5)}",
                "clause_text":           vtype[:80],
                "violation_description": vtype,
                "severity":              sev,
                "recommendation":        "Regularizar antes da próxima medição.",
                "legal_basis":           random.choice(["MMP-FIN-003","PJC-002","NR-35","Lei 12.846/2013"]),
            })
        alert_id = str(uuid.uuid4())
        doc = {
            "id":               alert_id,
            "query_id":         alert_id,   # ← partition key
            "alert_id":         alert_id,
            "document_id":      str(uuid.uuid4()),
            "document_name":    doc_name,
            "violations_count": n_viols,
            "risk_level":       risk,
            "violations":       viols_list,
            "created_at":       (datetime.now(timezone.utc) - timedelta(hours=random.randint(1,120))).isoformat(),
            "status":           "new",
            "type":             "alert",
        }
        if await _upsert(client, settings.AZURE_COSMOS_CONTAINER_ALERTS, doc):
            inserted += 1
    print(f"    ✓ {inserted} alertas proativos inseridos")
    return inserted


async def clear_containers(client) -> None:
    print("  Limpando dados existentes...")
    for cname in [
        settings.AZURE_COSMOS_CONTAINER_AUDIT,
        settings.AZURE_COSMOS_CONTAINER_METRICS,
        settings.AZURE_COSMOS_CONTAINER_ALERTS,
    ]:
        deleted = 0
        try:
            db   = client.get_database_client(settings.AZURE_COSMOS_DATABASE)
            cont = db.get_container_client(cname)
            async for item in cont.read_all_items():
                pk = item.get("query_id") or item.get("id")
                await cont.delete_item(item=item["id"], partition_key=pk)
                deleted += 1
        except Exception as e:
            print(f"    ⚠️  Erro ao limpar '{cname}': {e}")
        print(f"    ✓ {deleted} itens removidos de '{cname}'")


async def main():
    import argparse
    parser = argparse.ArgumentParser(description="RAG Forense — Seed de dados de demo")
    parser.add_argument("--clear", action="store_true", help="Limpa dados antes de inserir")
    args = parser.parse_args()

    print("\n🌱 RAG Forense v2.1 — Seed de Dados de Demonstração")
    print("=" * 55)

    if not settings.AZURE_COSMOS_ENDPOINT or not settings.AZURE_COSMOS_KEY:
        print("\n⚠️  AZURE_COSMOS_ENDPOINT ou AZURE_COSMOS_KEY não configurados no .env")
        return

    from azure.cosmos.aio import CosmosClient

    # "async with" garante que a conexão seja fechada corretamente ao final
    async with CosmosClient(
        url=settings.AZURE_COSMOS_ENDPOINT,
        credential=settings.AZURE_COSMOS_KEY
    ) as client:

        if args.clear:
            await clear_containers(client)
            print()

        total  = await seed_audit(client)
        total += await seed_metrics(client)
        total += await seed_alerts(client)

    n_historicas = len([q for q in QUERIES_HISTORICAS if q[1]])
    print(f"\n✅ {total} documentos inseridos no Cosmos DB")
    print(f"\n   O dashboard de métricas agora mostra:")
    print(f"   · ~{n_historicas} consultas históricas")
    print(f"   · 5 alertas proativos com violações reais")
    print(f"   · Gráficos de confiança, latência e agentes populados")
    print(f"\n   Dica: rode com --clear para resetar os dados antes do demo")


if __name__ == "__main__":
    asyncio.run(main())
