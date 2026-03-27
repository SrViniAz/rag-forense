"""Content Safety Service — RAG Forense v2"""
import re
from ..config import get_settings
from ..models.schemas import SafetyResult

settings = get_settings()

PII_PATTERNS = [
    (r"\b\d{3}\.\d{3}\.\d{3}-\d{2}\b", "CPF"),
    (r"\b\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}\b", "CNPJ"),
    (r"\b\d{4}[\s-]?\d{4}[\s-]?\d{4}[\s-]?\d{4}\b", "Cartão"),
    (r"(?i)senha\s*[:\=]\s*\S+", "Credencial"),
    (r"(?i)password\s*[:\=]\s*\S+", "Credencial"),
    (r"(?i)api[_-]?key\s*[:\=]\s*\S+", "API Key"),
]


class ContentSafetyService:
    def __init__(self):
        try:
            from azure.ai.contentsafety.aio import ContentSafetyClient
            from azure.core.credentials import AzureKeyCredential
            self.client = ContentSafetyClient(
                endpoint=settings.AZURE_CONTENT_SAFETY_ENDPOINT,
                credential=AzureKeyCredential(settings.AZURE_CONTENT_SAFETY_KEY),
            )
            self.available = bool(settings.AZURE_CONTENT_SAFETY_KEY)
        except Exception:
            self.available = False

    async def check_text(self, text: str) -> SafetyResult:
        blocked = []
        for pattern, label in PII_PATTERNS:
            if re.search(pattern, text):
                blocked.append(f"PII:{label}")

        if blocked:
            return SafetyResult(
                is_safe=False, blocked_categories=blocked,
                message=f"Dados sensíveis detectados: {', '.join(blocked)}. Reformule sem dados pessoais.",
            )

        if not self.available:
            return SafetyResult(is_safe=True)

        try:
            from azure.ai.contentsafety.models import AnalyzeTextOptions, TextCategory
            async with self.client:
                resp = await self.client.analyze_text(AnalyzeTextOptions(
                    text=text[:10000],
                    categories=[TextCategory.HATE, TextCategory.VIOLENCE,
                                TextCategory.SEXUAL, TextCategory.SELF_HARM],
                ))
                for item in (resp.categories_analysis or []):
                    if item.severity and item.severity >= 2:
                        blocked.append(str(item.category))
            if blocked:
                return SafetyResult(
                    is_safe=False, blocked_categories=blocked,
                    message=f"Conteúdo bloqueado pela política de IA Responsável: {', '.join(blocked)}",
                )
        except Exception:
            pass

        return SafetyResult(is_safe=True)

    async def check_response(self, text: str) -> SafetyResult:
        return await self.check_text(text)
