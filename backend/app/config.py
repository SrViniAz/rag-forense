"""RAG Forense v2 — Configuração Central com Key Vault + Managed Identity"""
from pydantic_settings import BaseSettings
from functools import lru_cache


class Settings(BaseSettings):
    AZURE_OPENAI_ENDPOINT: str = ""
    AZURE_OPENAI_API_KEY: str = ""
    AZURE_OPENAI_API_VERSION: str = "2024-08-01-preview"
    AZURE_OPENAI_DEPLOYMENT_CHAT: str = "gpt-4o"
    AZURE_OPENAI_DEPLOYMENT_EMBEDDING: str = "text-embedding-3-large"

    AZURE_SEARCH_ENDPOINT: str = ""
    AZURE_SEARCH_API_KEY: str = ""
    AZURE_SEARCH_INDEX_JURIDICO: str = "rag-forense-juridico"
    AZURE_SEARCH_INDEX_FINANCEIRO: str = "rag-forense-financeiro"
    AZURE_SEARCH_INDEX_COMPLIANCE: str = "rag-forense-compliance"
    AZURE_SEARCH_INDEX_SAUDE: str = "rag-forense-saude"
    AZURE_SEARCH_INDEX_CONTRATOS_EXTERNOS: str = "rag-forense-contratos-externos"

    AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT: str = ""
    AZURE_DOCUMENT_INTELLIGENCE_KEY: str = ""

    AZURE_CONTENT_SAFETY_ENDPOINT: str = ""
    AZURE_CONTENT_SAFETY_KEY: str = ""

    AZURE_COSMOS_ENDPOINT: str = ""
    AZURE_COSMOS_KEY: str = ""
    AZURE_COSMOS_DATABASE: str = "rag-forense"
    AZURE_COSMOS_CONTAINER_AUDIT: str = "audit-trail"
    AZURE_COSMOS_CONTAINER_METRICS: str = "query-metrics"
    AZURE_COSMOS_CONTAINER_TIMELINE: str = "agent-timeline"
    AZURE_COSMOS_CONTAINER_ALERTS: str = "proactive-alerts"
    AZURE_COSMOS_CONTAINER_DOCS: str = "document-registry"
    AZURE_COSMOS_CONTAINER_CACHE: str = "semantic-cache"

    AZURE_STORAGE_CONNECTION_STRING: str = ""
    AZURE_STORAGE_CONTAINER: str = "rag-forense-documents"

    AZURE_KEY_VAULT_URL: str = ""
    USE_MANAGED_IDENTITY: bool = False

    APPLICATIONINSIGHTS_CONNECTION_STRING: str = ""

    APP_NAME: str = "RAG Forense"
    APP_VERSION: str = "2.1.0"
    APP_ENV: str = "development"

    # Limiar calibrado: 0.60 evita falsos alertas em respostas corretas
    CONFIDENCE_THRESHOLD: float = 0.60
    # 8 chunks por agente: latência menor, MMR garante diversidade
    MAX_CHUNKS_PER_QUERY: int = 8
    MAX_UPLOAD_SIZE_MB: int = 50
    PROACTIVE_ANALYSIS_ENABLED: bool = True

    # Cache semântico no Cosmos DB
    SEMANTIC_CACHE_ENABLED: bool = True
    SEMANTIC_CACHE_SIMILARITY_THRESHOLD: float = 0.92
    SEMANTIC_CACHE_TTL_HOURS: int = 24

    class Config:
        env_file = "../.env"
        env_file_encoding = "utf-8"


@lru_cache()
def get_settings() -> Settings:
    s = Settings()
    if s.USE_MANAGED_IDENTITY and s.AZURE_KEY_VAULT_URL:
        try:
            from azure.identity import ManagedIdentityCredential
            from azure.keyvault.secrets import SecretClient
            cred = ManagedIdentityCredential()
            kv = SecretClient(vault_url=s.AZURE_KEY_VAULT_URL, credential=cred)
            for sn, attr in {
                "openai-api-key": "AZURE_OPENAI_API_KEY",
                "search-api-key": "AZURE_SEARCH_API_KEY",
                "cosmos-key": "AZURE_COSMOS_KEY",
                "docintel-key": "AZURE_DOCUMENT_INTELLIGENCE_KEY",
                "safety-key": "AZURE_CONTENT_SAFETY_KEY",
                "storage-connection": "AZURE_STORAGE_CONNECTION_STRING",
            }.items():
                try:
                    object.__setattr__(s, attr, kv.get_secret(sn).value)
                except Exception:
                    pass
        except ImportError:
            pass
    return s
