"""Ajuste manual e rastreável de categoria."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timezone

from .config import CONFIG_PADRAO, Configuracao
from .modelos import ORIGEM_USUARIO, AlteracaoCategoria, Lancamento
from .repositorio import Repositorio


def _aplicar(item: Lancamento, categoria: str, motivo: str) -> Lancamento:
    historico = item.historico_categoria
    if categoria != item.categoria:
        historico += (AlteracaoCategoria(
            item.categoria, categoria, datetime.now(timezone.utc), motivo),)
    # Mesmo sem mudança, a confirmação do usuário protege a categoria.
    return replace(item, categoria=categoria, categoria_origem=ORIGEM_USUARIO,
                   historico_categoria=historico)


def _validar(categoria: str, config: Configuracao) -> str:
    categoria = categoria.strip().lower()
    if categoria not in config.categorias_validas:
        raise ValueError(f"categoria desconhecida: {categoria!r}")
    return categoria


def ajustar_categoria(
    repositorio: Repositorio, id_lancamento: str, nova: str, *,
    motivo: str = "pedido do usuário", config: Configuracao = CONFIG_PADRAO,
) -> Lancamento:
    """Ajusta um lançamento pelo ID."""
    nova = _validar(nova, config)
    item = repositorio.obter(id_lancamento)
    if item is None:
        raise KeyError(f"lançamento não encontrado: {id_lancamento}")
    atualizado = _aplicar(item, nova, motivo)
    repositorio.salvar([atualizado])
    return atualizado


def ajustar_categorias_por_criterio(
    repositorio: Repositorio, criterio: Callable[[Lancamento], bool], nova: str, *,
    motivo: str = "pedido do usuário", config: Configuracao = CONFIG_PADRAO,
) -> list[Lancamento]:
    """Ajusta todos os lançamentos que satisfaçam o critério."""
    nova = _validar(nova, config)
    atualizados = [_aplicar(i, nova, motivo)
                   for i in repositorio.listar() if criterio(i)]
    repositorio.salvar(atualizados)
    return atualizados
