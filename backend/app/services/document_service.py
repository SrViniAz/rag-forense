"""Document Service — RAG Forense v2"""
import uuid, re
from typing import List, Tuple, Optional
from ..config import get_settings

settings = get_settings()


class DocumentChunk:
    def __init__(self, chunk_id, document_id, document_name, document_type,
                 text, page_number, section, section_level, char_start, char_end):
        self.chunk_id = chunk_id; self.document_id = document_id
        self.document_name = document_name; self.document_type = document_type
        self.text = text; self.page_number = page_number
        self.section = section; self.section_level = section_level
        self.char_start = char_start; self.char_end = char_end


class DocumentService:
    async def extract_and_chunk(
        self, file_bytes: bytes, document_id: str,
        document_name: str, document_type: str,
    ) -> Tuple[List[DocumentChunk], int]:
        # Tenta Azure Document Intelligence primeiro
        if settings.AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT and settings.AZURE_DOCUMENT_INTELLIGENCE_KEY:
            try:
                return await self._extract_with_di(file_bytes, document_id, document_name, document_type)
            except Exception:
                pass

        # Fallback: extração de texto simples
        try:
            text = file_bytes.decode("utf-8", errors="ignore")
        except Exception:
            text = ""

        chunks = self._hierarchical_chunk(text, document_id, document_name, document_type)
        pages = max(1, len(chunks) // 3)
        return chunks, pages

    async def _extract_with_di(
        self, file_bytes: bytes, document_id: str, document_name: str, document_type: str
    ) -> Tuple[List[DocumentChunk], int]:
        from azure.ai.documentintelligence import DocumentIntelligenceClient
        from azure.ai.documentintelligence.models import AnalyzeDocumentRequest
        from azure.core.credentials import AzureKeyCredential
        from azure.storage.blob.aio import BlobServiceClient

        # Upload ao Blob Storage — cria container se não existir
        blob_client = BlobServiceClient.from_connection_string(settings.AZURE_STORAGE_CONNECTION_STRING)
        blob_name = f"{document_id}/{document_name}"
        # Garantir que o container existe
        try:
            async with blob_client.get_container_client(settings.AZURE_STORAGE_CONTAINER) as cont_check:
                await cont_check.get_container_properties()
        except Exception:
            try:
                await blob_client.create_container(settings.AZURE_STORAGE_CONTAINER)
                import logging
                logging.getLogger(__name__).info(f"Container '{settings.AZURE_STORAGE_CONTAINER}' criado automaticamente")
            except Exception as ce:
                import logging
                logging.getLogger(__name__).warning(f"Não foi possível criar container: {ce}")
        blob_url = None
        try:
            async with blob_client.get_container_client(settings.AZURE_STORAGE_CONTAINER) as cont:
                async with cont.get_blob_client(blob_name) as bc:
                    await bc.upload_blob(file_bytes, overwrite=True)
                    blob_url = bc.url
        except Exception as be:
            import logging
            logging.getLogger(__name__).warning(f"Blob upload falhou, continuando sem Storage: {be}")

        # Analisa com Document Intelligence (somente se blob disponível)
        pages_count = 1
        if blob_url and settings.AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT and settings.AZURE_DOCUMENT_INTELLIGENCE_KEY:
            try:
                di_client = DocumentIntelligenceClient(
                    endpoint=settings.AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT,
                    credential=AzureKeyCredential(settings.AZURE_DOCUMENT_INTELLIGENCE_KEY),
                )
                poller = di_client.begin_analyze_document("prebuilt-layout", AnalyzeDocumentRequest(url_source=blob_url))
                result = poller.result()
                pages_count = len(result.pages) if result.pages else 1
            except Exception as die:
                import logging
                logging.getLogger(__name__).warning(f"Document Intelligence falhou, usando extração direta: {die}")

        full_text = ""
        if result.paragraphs:
            full_text = "\n\n".join([p.content for p in result.paragraphs if p.content])

        chunks = self._hierarchical_chunk(full_text, document_id, document_name, document_type)
        return chunks, pages_count

    def _hierarchical_chunk(
        self, text: str, document_id: str, document_name: str,
        document_type: str, chunk_size: int = 700, overlap: int = 100,
    ) -> List[DocumentChunk]:
        chunks = []
        paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
        current_chunk = ""
        current_section = "Introdução"
        current_page = 1
        para_count = 0
        global_pos = 0

        legal_headings = [
            r"^CLÁUSULA\s+", r"^§\s*\d+", r"^Art\.?\s*\d+",
            r"^ARTIGO\s+", r"^CAPÍTULO\s+", r"^SEÇÃO\s+",
            r"^ACÓRDÃO", r"^EMENTA", r"^\d+\.\s+[A-ZÁÉÍÓÚ]",
            r"^[IVX]+\.\s+[A-ZÁÉÍÓÚ]", r"^={3,}", r"^-{3,}",
        ]

        for para in paragraphs:
            is_heading = (
                len(para) < 100 and (
                    any(re.match(p, para, re.IGNORECASE) for p in legal_headings)
                    or para.isupper()
                )
            )

            if is_heading:
                if current_chunk.strip() and len(current_chunk.strip()) > 80:
                    chunks.append(DocumentChunk(
                        chunk_id=str(uuid.uuid4()), document_id=document_id,
                        document_name=document_name, document_type=document_type,
                        text=current_chunk.strip(), page_number=current_page,
                        section=current_section, section_level=1,
                        char_start=global_pos - len(current_chunk),
                        char_end=global_pos,
                    ))
                current_section = para[:80]
                current_chunk = para + "\n\n"
                para_count += 1
            else:
                words = len((current_chunk + para).split())
                if words > chunk_size and current_chunk.strip():
                    chunks.append(DocumentChunk(
                        chunk_id=str(uuid.uuid4()), document_id=document_id,
                        document_name=document_name, document_type=document_type,
                        text=current_chunk.strip(), page_number=current_page,
                        section=current_section, section_level=2,
                        char_start=global_pos - len(current_chunk),
                        char_end=global_pos,
                    ))
                    ow = current_chunk.split()
                    current_chunk = " ".join(ow[-overlap:]) + "\n\n" + para + "\n\n"
                else:
                    current_chunk += para + "\n\n"
                para_count += 1

            global_pos += len(para) + 2
            if para_count % 12 == 0:
                current_page += 1

        if current_chunk.strip() and len(current_chunk.strip()) > 80:
            chunks.append(DocumentChunk(
                chunk_id=str(uuid.uuid4()), document_id=document_id,
                document_name=document_name, document_type=document_type,
                text=current_chunk.strip(), page_number=current_page,
                section=current_section, section_level=2,
                char_start=global_pos - len(current_chunk), char_end=global_pos,
            ))

        return chunks
