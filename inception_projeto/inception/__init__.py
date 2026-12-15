"""Inception: normalização e processamento de lançamentos financeiros."""
from .categorias import ajustar_categoria, ajustar_categorias_por_criterio
from .config import CONFIG_PADRAO, Configuracao, RegraCategoria
from .fontes import CSV_BR, DICIONARIO_PADRAO, PerfilFonte, ler_csv
from .modelos import Lancamento, Natureza, TipoConta, TipoLancamento
from .processador import ResultadoProcessamento, processar_lancamentos
from .repositorio import RepositorioJSON, RepositorioMemoria, RepositorioSQLite

__all__ = [
    "CONFIG_PADRAO", "CSV_BR", "DICIONARIO_PADRAO", "Configuracao", "Lancamento",
    "Natureza", "PerfilFonte", "RegraCategoria", "RepositorioJSON",
    "RepositorioMemoria", "RepositorioSQLite", "ResultadoProcessamento",
    "TipoConta", "TipoLancamento", "ajustar_categoria",
    "ajustar_categorias_por_criterio", "ler_csv", "processar_lancamentos",
]
