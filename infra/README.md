# Infraestrutura Azure — RAG Forense v2.1

Guia completo para provisionar todos os recursos Azure necessários para o RAG Forense.
Os recursos abaixo foram utilizados na demonstração do **Microsoft/DIO Innovation Challenge 2026 — Desafio 05: Governed RAG**.

---

## Visão geral dos recursos

| Serviço | Tier | Finalidade |
|---|---|---|
| Azure OpenAI | Standard | GPT-4o (chat) + text-embedding-3-large |
| Azure AI Search | S1 | 5 índices especializados por domínio de agente |
| Azure Cosmos DB | Serverless | Audit trail, métricas, timeline, alertas, cache |
| Azure Document Intelligence | S0 | Extração estruturada de PDFs |
| Azure Content Safety | S0 | Filtro de PII, toxicidade e jailbreak |
| Azure Blob Storage | LRS | Armazenamento dos documentos originais |
| Azure Key Vault | Standard | Gerenciamento de secrets em produção |
| Azure Container Apps | Consumption | Deploy containerizado com escala zero |
| Azure Application Insights | — | Observabilidade e rastreamento de latência |

---

## Passo a passo — provisionamento manual (Portal Azure)

### 1. Grupo de recursos

```bash
az group create \
  --name rg-rag-forense \
  --location eastus2
```

---

### 2. Azure OpenAI

**Portal:** Marketplace → Azure OpenAI → Create

- **Resource group:** rg-rag-forense
- **Region:** East US 2 (recomendado para disponibilidade de GPT-4o)
- **Name:** openai-rag-forense
- **Pricing tier:** Standard S0

Após criar, acesse **Model deployments** e crie dois deployments:

| Deployment name | Model | Version |
|---|---|---|
| `gpt-4o` | GPT-4o | 2024-08-06 |
| `text-embedding-3-large` | text-embedding-3-large | 1 |

Copie o **Endpoint** e a **API Key** para o `.env`.

---

### 3. Azure AI Search

**Portal:** Marketplace → Azure AI Search → Create

- **Resource group:** rg-rag-forense
- **Service name:** search-rag-forense
- **Region:** East US 2
- **Pricing tier:** Standard S1

> Os 5 índices são criados automaticamente quando o servidor FastAPI inicia pela primeira vez (`ensure_indexes_exist`).

Copie o **Endpoint** e a **Admin Key** para o `.env`.

---

### 4. Azure Cosmos DB

**Portal:** Marketplace → Azure Cosmos DB → Create → **NoSQL API**

- **Resource group:** rg-rag-forense
- **Account name:** cosmos-rag-forense
- **Region:** East US 2
- **Capacity mode:** Serverless

#### Containers

5 containers são criados automaticamente pelo `AuditService.ensure_containers()`:

| Container | Partition key | Criação |
|---|---|---|
| `audit-trail` | `/query_id` | Automática |
| `query-metrics` | `/query_id` | Automática |
| `agent-timeline` | `/query_id` | Automática |
| `proactive-alerts` | `/query_id` | Automática |
| `document-registry` | `/query_id` | Automática |

1 container precisa ser criado **manualmente** antes de iniciar:

**Portal → Cosmos DB → Data Explorer → New Container**
- Database id: `rag-forense`
- Container id: `semantic-cache`
- Partition key: `/id`

Copie o **URI** e a **Primary Key** para o `.env`.

#### Configuração de firewall

Para desenvolvimento local:
**Portal → Cosmos DB → Networking → "All networks"** → Save

Para produção, configure apenas os IPs/VNets necessários.

---

### 5. Azure Document Intelligence

**Portal:** Marketplace → Document Intelligence (antigo Form Recognizer) → Create

- **Resource group:** rg-rag-forense
- **Name:** docintel-rag-forense
- **Region:** East US 2
- **Pricing tier:** S0

Copie o **Endpoint** e a **Key 1** para o `.env`.

---

### 6. Azure Content Safety

**Portal:** Marketplace → Content Safety → Create

- **Resource group:** rg-rag-forense
- **Name:** safety-rag-forense
- **Region:** East US 2
- **Pricing tier:** S0

Copie o **Endpoint** e a **Key 1** para o `.env`.

---

### 7. Azure Blob Storage

**Portal:** Marketplace → Storage account → Create

- **Resource group:** rg-rag-forense
- **Storage account name:** stragforense (sem hífens)
- **Region:** East US 2
- **Redundancy:** LRS (suficiente para desenvolvimento)

Após criar, vá em **Containers** → **+ Container**:
- Name: `rag-forense-documents`
- Public access: Private

Copie a **Connection string** (Access Keys → Connection string) para o `.env`.

---

### 8. Azure Key Vault (produção)

**Portal:** Marketplace → Key Vault → Create

- **Resource group:** rg-rag-forense
- **Name:** kv-rag-forense
- **Region:** East US 2
- **Pricing tier:** Standard

Para usar em produção, adicione os secrets com os mesmos nomes das variáveis de ambiente e ative `USE_MANAGED_IDENTITY=true` no `.env`.

---

### 9. Azure Container Apps (deploy em produção)

```bash
# Criar ambiente
az containerapp env create \
  --name env-rag-forense \
  --resource-group rg-rag-forense \
  --location eastus2

# Deploy da aplicação
az containerapp create \
  --name rag-forense-app \
  --resource-group rg-rag-forense \
  --environment env-rag-forense \
  --image SEU_REGISTRY/rag-forense:latest \
  --target-port 8000 \
  --ingress external \
  --min-replicas 0 \
  --max-replicas 5 \
  --env-vars \
    AZURE_OPENAI_ENDPOINT=secretref:openai-endpoint \
    AZURE_OPENAI_API_KEY=secretref:openai-key \
    USE_MANAGED_IDENTITY=true
```

---

### 10. Application Insights

**Portal:** Marketplace → Application Insights → Create

- **Resource group:** rg-rag-forense
- **Name:** insights-rag-forense
- **Region:** East US 2

Copie a **Connection String** para o `.env`.

---

## Script de provisionamento rápido (Azure CLI)

```bash
#!/bin/bash
# Provisionar todos os recursos de uma vez (sem OpenAI — requer aprovação manual)

RG="rg-rag-forense"
LOC="eastus2"
PREFIX="rag-forense"

az group create --name $RG --location $LOC

az search service create \
  --name "search-${PREFIX}" \
  --resource-group $RG \
  --sku Standard \
  --location $LOC

az cosmosdb create \
  --name "cosmos-${PREFIX}" \
  --resource-group $RG \
  --locations regionName=$LOC \
  --capabilities EnableServerless

az storage account create \
  --name "st${PREFIX//-/}" \
  --resource-group $RG \
  --location $LOC \
  --sku Standard_LRS

az keyvault create \
  --name "kv-${PREFIX}" \
  --resource-group $RG \
  --location $LOC

az monitor app-insights component create \
  --app "insights-${PREFIX}" \
  --resource-group $RG \
  --location $LOC \
  --kind web
```

> **Azure OpenAI** requer aprovação de acesso separada em [aka.ms/oaiapply](https://aka.ms/oaiapply). Crie manualmente pelo Portal após aprovação.

---

## Estimativa de custo (desenvolvimento)

| Serviço | Estimativa mensal |
|---|---|
| Azure OpenAI GPT-4o | ~$15–40 (dependendo do uso) |
| Azure AI Search S1 | ~$245 |
| Azure Cosmos DB Serverless | ~$1–5 |
| Document Intelligence S0 | ~$1–10 |
| Content Safety S0 | ~$1–5 |
| Blob Storage LRS | < $1 |
| Key Vault Standard | < $1 |
| **Total estimado** | **~$265–310/mês** |

Para o hackathon, use os créditos Azure fornecidos pela Microsoft.
