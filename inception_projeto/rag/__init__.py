"""Memória de médio prazo (RAG), independente de LLM, embeddings e banco."""
from .interfaces import CATEGORIAS, Memory, EmbeddingProvider, VectorStore
from .manager import DEFINICAO_MEMORIA, MemoryManager, RagSettings

__all__ = ["CATEGORIAS", "DEFINICAO_MEMORIA", "EmbeddingProvider", "Memory",
           "MemoryManager", "RagSettings", "VectorStore"]
