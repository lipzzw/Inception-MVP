"""Declarações das ferramentas de escrita e o despacho para o Escritor."""
from __future__ import annotations

from typing import Any

from database_writer import FORMAS, Escritor, Plano

CATEGORIAS = [
    "alimentacao", "transporte", "moradia", "saude", "lazer", "assinaturas",
    "compras", "dividas", "outros", "receitas", "transferencia_interna",
    "a_classificar",
]


def _s(descricao: str = "", **extra: Any) -> dict[str, Any]:
    return {"type": "string", "description": descricao, **extra}


DINHEIRO = _s("valor em reais, ex.: '1420,50'")
DATA = _s("YYYY-MM-DD; converta 'hoje', 'ontem', 'dia 15'")
INTEIRO = {"type": "integer"}
CATEGORIA = _s(enum=CATEGORIAS)
FORMA = _s(enum=list(FORMAS))


def _f(ferramenta: str, resumo: str, obrigatorios: str, /,
       **props: Any) -> dict[str, Any]:
    return {"name": ferramenta, "description": resumo, "input_schema": {
        "type": "object", "properties": props,
        "required": obrigatorios.split(), "additionalProperties": False}}


DEFINICOES = [
    _f("registrar_gasto", "Compra ou gasto avulso, à vista ou parcelado.",
       "descricao valor categoria forma_pagamento", descricao=_s(), valor=DINHEIRO,
       categoria=CATEGORIA, forma_pagamento=FORMA, conta=_s("banco ou cartão"),
       data=DATA, parcelas=INTEIRO,
       valor_e_da_parcela={"type": "boolean",
                           "description": "true se o valor for de CADA parcela"}),
    _f("registrar_estorno", "Devolução (total ou parcial) de uma compra já registrada. "
       "Obtenha o id com buscar_lancamentos.", "id_lancamento",
       id_lancamento=_s(), valor=DINHEIRO, data=DATA),
    _f("registrar_transferencia", "Dinheiro movido entre contas do próprio usuário "
       "(não é gasto nem receita).", "origem destino valor", origem=_s(), destino=_s(),
       valor=DINHEIRO, data=DATA),
    _f("registrar_receita", "Dinheiro recebido.", "descricao valor",
       descricao=_s(), valor=DINHEIRO, forma_pagamento=FORMA, conta=_s(), data=DATA),
    _f("editar_lancamento", "Corrige ou marca como pago um lançamento. Obtenha o id "
       "com buscar_lancamentos.", "id_lancamento", id_lancamento=_s(), valor=DINHEIRO,
       descricao=_s(), categoria=CATEGORIA, data=DATA,
       natureza=_s(enum=["pago", "pendente"])),
    _f("excluir_lancamento", "Apaga um lançamento errado.", "id_lancamento",
       id_lancamento=_s()),
    _f("criar_recorrencia", "Assinatura ou conta que se repete.",
       "nome valor categoria especie", nome=_s(), valor=DINHEIRO, categoria=CATEGORIA,
       especie=_s(enum=["assinatura", "conta"]),
       periodicidade=_s(enum=["mensal", "anual"]), dia_vencimento=INTEIRO,
       forma_pagamento=FORMA, conta=_s()),
    _f("pagar_recorrencia", "Pagamento de assinatura/conta já cadastrada.", "nome",
       nome=_s(), valor=DINHEIRO, data=DATA),
    _f("cancelar_recorrencia", "Cancela assinatura ou conta recorrente.", "nome",
       nome=_s()),
    _f("pagar_fatura", "Pagamento da fatura de um cartão. NÃO é um gasto novo.",
       "cartao valor", cartao=_s(), valor=DINHEIRO, conta_origem=_s(), data=DATA),
    _f("registrar_emprestimo", "Empréstimo tomado.",
       "descricao valor_recebido parcelas valor_parcela", descricao=_s(),
       valor_recebido=DINHEIRO, parcelas=INTEIRO, valor_parcela=DINHEIRO,
       data=DATA, dia_vencimento=INTEIRO, conta=_s()),
    _f("definir_orcamento", "Limite mensal de uma categoria.", "categoria limite",
       categoria=CATEGORIA, limite=DINHEIRO),
    _f("criar_meta", "Cria ou altera uma meta financeira.", "nome valor_alvo",
       nome=_s("ex.: viagem"), valor_alvo=DINHEIRO, prazo=DATA),
    _f("aportar_meta", "Guarda dinheiro numa meta existente.", "nome valor",
       nome=_s(), valor=DINHEIRO),
    _f("atualizar_conta", "Saldo de uma conta, ou dias de fechamento/vencimento de "
       "um cartão.", "nome", nome=_s(), tipo=_s(enum=["conta", "cartao"]),
       saldo=DINHEIRO, dia_fechamento=INTEIRO, dia_vencimento=INTEIRO),
]
NOMES_ESCRITA = frozenset(d["name"] for d in DEFINICOES)


def preparar(escritor: Escritor, nome: str, argumentos: dict[str, Any]) -> Plano:
    """Valida e monta o plano. Não grava nada."""
    if nome not in NOMES_ESCRITA:
        raise ValueError(f"ferramenta desconhecida: {nome}")
    plano: Plano = getattr(escritor, nome)(**argumentos)
    return plano
