"""Todas as regras configuráveis ficam aqui."""
from __future__ import annotations

from dataclasses import dataclass

from .modelos import Natureza, TipoLancamento


@dataclass(frozen=True)
class RegraCategoria:
    """Regra por palavra-chave. A primeira regra que casar vence.

    Os termos são comparados sem acento, sem diferenciar maiúsculas e apenas
    como palavras inteiras.
    """

    nome: str
    categoria: str
    termos: tuple[str, ...]
    tipo: TipoLancamento | None = None  # None: vale para entrada e saída


REGRAS_CATEGORIA: tuple[RegraCategoria, ...] = (
    # A ordem importa: regras mais específicas primeiro.
    RegraCategoria("transferencia", "transferencia_interna", (
        "transferencia entre contas", "mesma titularidade",
        "pagamento de fatura", "pagamento fatura", "pagamento recebido",
    )),
    RegraCategoria("salario", "receitas",
                   ("salario", "proventos", "bolsa estagio"),
                   TipoLancamento.ENTRADA),
    RegraCategoria("saude", "saude", (
        "farmacia", "drogaria", "drogasil", "posto de saude", "clinica",
        "hospital", "laboratorio",
    )),
    RegraCategoria("assinaturas", "assinaturas",
                   ("netflix", "spotify", "amazon prime", "disney plus")),
    RegraCategoria("alimentacao", "alimentacao", (
        "ifood", "uber eats", "restaurante", "lanchonete", "padaria",
        "supermercado", "mercadinho", "atacadao",
    )),
    RegraCategoria("transporte", "transporte", (
        "uber", "99app", "99 pop", "posto", "combustivel", "estacionamento",
        "metro", "onibus",
    )),
    RegraCategoria("moradia", "moradia",
                   ("aluguel", "condominio", "neoenergia", "compesa", "energia")),
    RegraCategoria("lazer", "lazer", ("cinema", "show", "ingresso", "steam")),
)


@dataclass(frozen=True)
class Configuracao:
    """Parâmetros do motor de regras. Crie outra instância para customizar."""

    categorias_validas: frozenset[str] = frozenset({
        "alimentacao", "transporte", "moradia", "saude", "lazer",
        "assinaturas", "transferencia_interna", "receitas", "a_classificar",
        "compras", "dividas", "outros",
    })
    categoria_padrao: str = "a_classificar"
    regras_categoria: tuple[RegraCategoria, ...] = REGRAS_CATEGORIA

    sinonimos_tipo: tuple[tuple[str, TipoLancamento], ...] = (
        ("entrada", TipoLancamento.ENTRADA), ("credito", TipoLancamento.ENTRADA),
        ("credit", TipoLancamento.ENTRADA), ("c", TipoLancamento.ENTRADA),
        ("saida", TipoLancamento.SAIDA), ("debito", TipoLancamento.SAIDA),
        ("debit", TipoLancamento.SAIDA), ("d", TipoLancamento.SAIDA),
    )
    sinonimos_natureza: tuple[tuple[str, Natureza], ...] = (
        ("pago", Natureza.PAGO), ("paga", Natureza.PAGO),
        ("efetivado", Natureza.PAGO), ("efetivada", Natureza.PAGO),
        ("pendente", Natureza.PENDENTE), ("agendado", Natureza.PENDENTE),
        ("aberta", Natureza.PENDENTE), ("a vencer", Natureza.PENDENTE),
    )

    # Parcelamento com palavra-chave: "PARC 02/06", "PARCELA 2 DE 6".
    padroes_parcela_explicita: tuple[str, ...] = (
        r"\bPARC(?:ELA)?\.?\s*(\d{1,2})\s*(?:/|DE)\s*(\d{1,2})(?![\d/])",
    )
    # "02/10" solto pode ser uma data. Só vale em cartão, com dois dígitos
    # de cada lado e no FIM da descrição.
    padrao_parcela_posicional: str | None = r"(?<![\d/])(\d{2})/(\d{2})\s*$"

    # Regex com grupo "estabelecimento". Vazio por padrão: só adicione padrões
    # que o seu banco garanta, para não inventar dado.
    padroes_estabelecimento: tuple[str, ...] = ()


CONFIG_PADRAO = Configuracao()
