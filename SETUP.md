# Como rodar o RAG Forense localmente

## Pré-requisitos

- Python 3.11+
- Conta Azure com os recursos provisionados (veja [`infra/README.md`](infra/README.md))
- Git

## Instalação

```bash
# 1. Clonar o repositório
git clone https://github.com/SEU_USUARIO/rag-forense-v2.git
cd rag-forense-v2

# 2. Configurar credenciais
cp .env.example .env
# Abrir .env e preencher com suas credenciais Azure

# 3. Criar ambiente virtual e instalar dependências
cd backend
python -m venv .venv
# Windows:
.venv\Scripts\activate
# Linux/macOS:
source .venv/bin/activate

pip install -r requirements.txt

# 4. Voltar para a raiz do projeto
cd ..
```

## Configuração do Cosmos DB

Antes de rodar, crie o container de cache semântico manualmente:

**Portal Azure → Cosmos DB → Data Explorer → New Container**
- Database: `rag-forense`
- Container id: `semantic-cache`
- Partition key: `/id`

## Inicialização

```bash
# 5. Indexar políticas de demonstração
python scripts/ingest_policies.py

# 6. Popular dados históricos de demo (métricas, auditoria, alertas)
python scripts/seed_demo_data.py

# 7. Iniciar o servidor
cd backend
uvicorn app.main:app --reload --port 8000
```

Acesse: **http://localhost:8000**

## Verificação

O log de inicialização deve mostrar:
```
🚀 RAG Forense v2.1 iniciando — Multi-Agente + Cache Semântico
✅ 5 índices AI Search + Cosmos DB inicializados
```

## Comandos úteis

```bash
# Pre-aquecer o cache com as queries de demonstração (~7 min)
python scripts/ingest_policies.py --prewarm

# Resetar dados de demo antes de uma apresentação
python scripts/seed_demo_data.py --clear

# Rodar sem reindexar (apenas pre-warm)
python scripts/ingest_policies.py --only-prewarm
```

## Variáveis de ambiente

Todas as variáveis estão documentadas em [`.env.example`](.env.example) com comentários explicativos.

> **ConstrutécBR Infraestrutura S.A.** é uma empresa fictícia criada exclusivamente para demonstração no Microsoft/DIO Innovation Challenge 2026.
