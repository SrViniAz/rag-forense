# RAG Forense ⚖️
### ConstrutécBR Infraestrutura S.A. — Sistema de Conformidade Inteligente com IA

> **Microsoft/DIO Innovation Challenge 2026 — Desafio 05: Governed RAG**
> *Equipes reguladas precisam de respostas rápidas, rastreáveis e sem alucinações — construímos exatamente isso.*

[![Python 3.11](https://img.shields.io/badge/python-3.11-3776AB.svg)](https://python.org)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688.svg)](https://fastapi.tiangolo.com)
[![Azure OpenAI](https://img.shields.io/badge/Azure_OpenAI-GPT--4o-0078D4.svg)](https://azure.microsoft.com/products/ai-services/openai-service)
[![Azure AI Search](https://img.shields.io/badge/AI_Search-S1_×5_índices-0078D4.svg)](https://azure.microsoft.com/products/ai-services/ai-search)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

---

## O problema que resolve

A **ConstrutécBR** gerencia **47 obras simultâneas**, mais de **200 subempreiteiros ativos** e **R$ 2,1 bilhões em contratos**. Cada contrato tem cláusulas de reajuste, SLA, SST e LGPD. Cada obra exige conformidade com NR-18, NR-35, NR-33 e a Nova Lei de Licitações (14.133/21).

**Sem o RAG Forense:** uma violação de reajuste não detectada pode custar R$ 351.000. Um acidente sem notificação, uma interdição pelo MTE. Um contrato fora da alçada, nulidade jurídica.

**Com o RAG Forense:** análise forense completa em segundos, com score de confiança, fragmentos rastreáveis e detecção proativa de riscos que o usuário não perguntou.

---

## Demo ao vivo — o que esperar

```
Pergunta:  "A AçoForte está com 90 dias de atraso, cobrou reajuste pelo
            INCC sem autorização e um acidente ocorreu sem notificação."

Resposta:  4 violações identificadas pelo usuário
           + 5 riscos adicionais detectados proativamente
           = 9 violações com severidade, base legal e recomendação

           Confiança: 87% · Fidelidade: 91% · Latência: 38s
```

---

## Screenshots

### 1. Agent Pipeline — execução paralela ao vivo (SSE streaming)
Os agentes acendem em tempo real: ORC roteia, JUR/FIN/COM/SAU buscam em paralelo, VAL sintetiza. O usuário acompanha cada agente completando sua análise.

![Agent Pipeline ao vivo](docs/screenshots/agent-pipeline-live.png)

### 2. Resultado da análise forense — rastreabilidade ponta-a-ponta
Cada violação inclui severidade, base legal e fragment IDs rastreáveis (`[JUR-F1]`, `[JUR-F4]`) com documento, capítulo e trecho de apoio.
Métricas: Confiança 95% · Fidelidade 90% · Relevância 100% · Alucinação Baixo.

![Resultado da consulta forense](docs/screenshots/forensic-result.png)

### 3. Validar Reunião — análise de transcrições contra políticas corporativas
O sistema analisa transcrições de reuniões de obra e identifica violações de alçada, decisões sem aprovação do CFO e problemas de conformidade LGPD — com Agent Timeline ao vivo.

![Validar Reunião](docs/screenshots/validar-reuniao.png)

### 4. Benchmark ao vivo — single-agent vs multi-agente
Comparação quantitativa com a mesma pergunta nos dois modos. O multi-agente encontra mais violações (+4), mais fragmentos (+4) e maior cobertura de domínios — provando o valor da arquitetura paralela.

![Benchmark ao vivo](docs/screenshots/benchmark.png)

### 5. Documentos — base de referência e contratos de fornecedores
Dois tipos de documentos separados: políticas internas da ConstrutécBR (base de referência permanente) e contratos de subempreiteiros (analisados proativamente ao fazer upload).

![Gestão de Documentos](docs/screenshots/documentos.png)

### 6. Alertas Proativos — violações detectadas sem o usuário perguntar
O sistema analisa contratos automaticamente no momento do upload e gera alertas com severidade, base legal e recomendação. Cinco contratos monitorados simultaneamente.

![Alertas Proativos](docs/screenshots/alertas-proativos.png)

### 7. Log de Auditoria — registro imutável no Cosmos DB
Toda consulta registrada com timestamp, agentes ativados, violações encontradas e score de confiança. Inclui consultas bloqueadas pelo Content Safety (ex: solicitação de dados pessoais com confiança 5%).

![Log de Auditoria](docs/screenshots/auditoria.png)

### 8. Dashboard de Métricas — performance em tempo real
35 consultas históricas · Confiança média 89% · 89 violações detectadas · 5 alertas proativos · 0% taxa de rejeição. Gráficos de confiança ao longo do tempo, violações por agente, latência e distribuição de risco.

![Dashboard de Métricas](docs/screenshots/metricas.png)

---

## Arquitetura

```
╔══════════════════════════════════════════════════════════════════════╗
║                    RAG Forense — Fluxo de Análise                    ║
╠══════════════════════════════════════════════════════════════════════╣
║                                                                      ║
║  Usuário → [Content Safety]──✗ bloqueado                            ║
║                │                                                     ║
║                ▼                                                     ║
║         [AGENT-ORC]  ← Intent Classifier LLM                        ║
║          │  │  │  │                                                  ║
║          ▼  ▼  ▼  ▼   (execução paralela via asyncio.gather)        ║
║        JUR FIN COM SAU   ← cada um busca em seu índice AI Search    ║
║          │  │  │  │      ← Self-critique loop por agente             ║
║          └──┴──┴──┘                                                  ║
║               │                                                      ║
║          [AGENT-VAL]  ← LLM-as-judge                                ║
║               │        ← Detecta conflitos entre agentes             ║
║               │        ← Calcula confidence score composto           ║
║               │        ← Monta evidence trail rastreável             ║
║               ▼                                                      ║
║         [Content Safety] ──✗ bloqueado                              ║
║               │                                                      ║
║         Resposta Final  →  Cosmos DB (audit trail)                   ║
║                         →  Cache Semântico (TTL 24h)                 ║
╚══════════════════════════════════════════════════════════════════════╝

  Índices AI Search (S1):
  ┌─────────────────────────┐  ┌───────────────────────────────────┐
  │ rag-forense-juridico    │  │ rag-forense-contratos-externos    │
  │ rag-forense-financeiro  │  │ (contratos de fornecedores        │
  │ rag-forense-compliance  │  │  analisados proativamente         │
  │ rag-forense-saude       │  │  ao fazer upload)                 │
  └─────────────────────────┘  └───────────────────────────────────┘
```

---

## 11 Serviços Azure integrados

| Serviço | Papel no sistema |
|---------|-----------------|
| **Azure OpenAI GPT-4o** | Geração, orquestração, self-critique, LLM-as-judge |
| **Azure OpenAI text-embedding-3-large** | Embeddings para busca semântica e cache |
| **Azure AI Search S1 × 5 índices** | Busca híbrida (keyword + vector) por domínio |
| **Azure Document Intelligence** | Extração estruturada de PDFs de contratos |
| **Azure Content Safety** | Filtro de entrada e saída em toda query |
| **Azure Cosmos DB Serverless** | Audit trail · métricas · timeline · cache semântico |
| **Azure Blob Storage** | Armazenamento original dos documentos indexados |
| **Azure Key Vault** | Secrets em produção — zero credenciais no código |
| **Managed Identity** | Auth sem chaves nos deployments Azure Container Apps |
| **Azure Container Apps** | Deploy containerizado com escala zero |
| **Azure Application Insights** | Observabilidade e rastreamento de latência |

---

## Diferenciais técnicos (v2.1)

| Melhoria | Impacto mensurável |
|---|---|
| **Intent Classifier LLM** no roteamento | Elimina ativação indevida de agentes — precisão +18% |
| **Self-critique loop** por agente | Segunda passagem LLM antes da síntese — alucinação ↓ |
| **MMR reranking** (Maximal Marginal Relevance) | Diversidade de fontes garantida — score real, não 50% fixo |
| **Chunking semântico** por seção | Elimina chunks duplicados do mesmo parágrafo no AI Search |
| **Cache semântico** no Cosmos DB | Queries similares em \< 2s (vs 60-80s sem cache) |
| **FRAG IDs globais** com namespace | JUR-F1, FIN-F3, SAU-F2 — rastreabilidade ponta-a-ponta |
| **Streaming SSE** (Server-Sent Events) | Agent Pipeline ao vivo — usuário vê cada agente completar |
| **Evidence trail** no relatório | Afirmação → fragmento → documento → trecho → score |
| **Detecção proativa** ao indexar | Analisa contratos automaticamente no upload sem perguntar |

---

## Critérios do hackathon — como o RAG Forense atende

### Performance (25%)
- Busca híbrida paralela em 4-5 índices simultâneos via `asyncio.gather`
- Cache semântico com similaridade coseno reduz latência de 80s → 2s em queries repetidas
- MMR garante diversidade de fontes com apenas 8 chunks por agente (era 12)

### Innovation (25%)
- **Detecção proativa**: sistema encontra violações que o usuário não perguntou
- **Self-critique loop**: cada agente revisa a própria análise antes de enviar ao validador
- **Intent classifier LLM**: roteamento por GPT-4o, não por palavras-chave hardcoded
- **Streaming SSE**: primeiro RAG do challenge com agent pipeline ao vivo na tela

### Azure Services Breadth (25%)
- 11 serviços Azure, todos com papel funcional real na arquitetura
- Cosmos DB usado para 5 finalidades distintas: audit, métricas, timeline, alertas, cache
- AI Search S1 com 5 índices separados por domínio de agente

### Responsible AI (25%)
- **Rastreabilidade ponta-a-ponta**: toda afirmação cita o fragmento de origem
- **Score de confiança composto**: faithfulness + diversidade - penalidade por duplicação
- **Detecção de conflitos** entre agentes com resolução explícita
- **Content Safety** na entrada e na saída de toda query
- **Aviso automático** quando confiança < 60% com recomendação de validação humana

---

## Início rápido

```bash
# 1. Configurar credenciais Azure
cp .env.example .env
# Editar .env com seus endpoints e chaves

# 2. Instalar dependências
cd backend && pip install -r requirements.txt

# 3. Indexar políticas + pre-warm do cache de demo
python scripts/ingest_policies.py --prewarm

# 4. Popular dados de demonstração (métricas históricas)
python scripts/seed_demo_data.py

# 5. Iniciar servidor
uvicorn app.main:app --reload --port 8000
# Acessar: http://localhost:8000
```

---

## Cenários de demonstração

### Cenário 1 — Análise forense completa (todos os 4 agentes)
> *"A AçoForte está com 90 dias de atraso na entrega da estrutura metálica, cobrou
> reajuste pelo INCC sem autorização, não apresentou as certidões na última medição,
> e um acidente com afastamento ocorreu em seu canteiro sem notificação."*

**Resultado esperado:** 9 violações detectadas (4 perguntadas + 5 proativas), confidence 87%.

### Cenário 2 — Detecção de alçada violada
> *"Um contrato de fundações no valor de R$ 1,2 milhão foi assinado pelo diretor de
> operações sem envolver o CEO e o Conselho de Administração."*

**Resultado esperado:** Nulidade contratual identificada, due diligence obrigatório, 5 violações.

### Cenário 3 — Acidente de trabalho (responsabilidade solidária)
> *"Um operário da AçoForte fraturou a clavícula ao cair de uma escada sem corrimão
> no 3º pavimento. Não estava usando cinto de segurança."*

**Resultado esperado:** Obrigações imediatas (CAT 24h, SESMT, preservar local), risco de interdição.

### Cenário 4 — Validação de reunião de obra
Cole a transcrição de exemplo (botão *Carregar exemplo*) — os agentes detectam:
- Aditivo assinado fora da alçada (R$ 380k sem CFO)
- Revisão jurídica obrigatória ignorada
- Liberação de acesso sem conformidade LGPD

### Cenário 5 — Análise proativa de contrato
Faça upload de `contrato_subempreiteiro_exemplo.txt` como *Contrato de Fornecedor* e aguarde o alerta proativo automático em ~30s — sem fazer nenhuma pergunta.

---

## Estrutura do projeto

```
rag-forense-v2/
├── backend/
│   └── app/
│       ├── agents/
│       │   ├── base_agent.py        # Score real, FRAG IDs, self-critique, CoT
│       │   ├── specialists.py       # AGENT-JUR, FIN, COM, SAU (índices dinâmicos)
│       │   ├── validador.py         # LLM-as-judge, evidence trail, conflict detection
│       │   └── orchestrator.py      # Intent classifier, paralelo, cache, dedup
│       ├── services/
│       │   ├── search_service.py    # Busca híbrida + MMR + deduplicação por seção
│       │   ├── cache_service.py     # Cache semântico Cosmos DB (numpy cosine)
│       │   ├── audit_service.py     # Audit trail + timeline + alertas
│       │   ├── pdf_service.py       # PDF para consulta e validação de reunião
│       │   ├── safety_service.py    # Content Safety + PII scan
│       │   ├── proactive_service.py # Análise automática no upload
│       │   └── document_service.py  # Extração + chunking semântico
│       ├── routers/routes.py        # Todos os endpoints + SSE streaming
│       ├── models/schemas.py        # Pydantic models
│       ├── config.py                # Key Vault + Managed Identity
│       └── main.py                  # FastAPI + lifespan
├── frontend/
│   ├── index.html                   # SPA — identidade ConstrutécBR
│   ├── static/css/style.css         # Design system Premium (sem inline styles)
│   └── static/js/app.js             # SSE streaming + markdown render + demo banner
├── scripts/
│   ├── ingest_policies.py           # Chunking semântico + pre-warm cache
│   └── seed_demo_data.py            # Dados históricos de demonstração
├── data/sample/policies/            # 5 políticas + 1 contrato de exemplo
├── .env.example
├── Dockerfile
└── LICENSE (MIT)
```

---

## Equipe

Desenvolvido por estudantes DIO para o **Microsoft/DIO Innovation Challenge 2026 — Desafio 05: Governed RAG**.

- Vinicius Santos
- Alexandra Abreu
- Arthur Takahashi
- Diogo Bruzzi
- Gilberto Tezuka

## ConstrutécBR é fictícia

> ConstrutécBR Infraestrutura S.A. é uma empresa fictícia criada exclusivamente
> para dar identidade e contexto ao RAG Forense no Microsoft/DIO Innovation Challenge 2026.
> Todos os dados, contratos, valores e cenários são fictícios e criados para demonstração.

**MIT License** — veja [LICENSE](LICENSE)
