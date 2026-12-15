"""Motor de regras: funções puras, sem acesso a arquivo ou banco."""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from .config import Configuracao
from .conversores import ErroValidacao, normalizar_texto
from .modelos import Natureza, TipoConta, TipoLancamento


def definir_tipo(valor: Decimal, tipo_conta: TipoConta, informado: object,
                 config: Configuracao) -> TipoLancamento:
    """Define entrada/saída.

    Convenção dos sinais: na conta, negativo é saída; na fatura de cartão,
    positivo é compra (saída) e negativo é estorno/crédito (entrada).
    Um tipo informado pela fonte prevalece sobre o sinal positivo, mas um
    valor negativo que o contradiga é tratado como erro.
    """
    negativo = (TipoLancamento.SAIDA if tipo_conta is TipoConta.CONTA
                else TipoLancamento.ENTRADA)
    if informado is not None:
        tipo = dict(config.sinonimos_tipo).get(normalizar_texto(str(informado)))
        if tipo is None:
            raise ErroValidacao(f"tipo desconhecido: {informado!r}")
        if valor < 0 and tipo is not negativo:
            raise ErroValidacao("sinal do valor contradiz o tipo informado")
        return tipo
    if valor < 0:
        return negativo
    return (TipoLancamento.ENTRADA if tipo_conta is TipoConta.CONTA
            else TipoLancamento.SAIDA)


def definir_natureza(data: date, vencimento: date | None, tipo_conta: TipoConta,
                     informado: object, referencia: date,
                     config: Configuracao) -> tuple[Natureza, bool]:
    """Retorna (natureza, foi_inferida).

    Sem status explícito, item de cartão fica pendente: vencimento no passado
    não prova que a fatura foi paga.
    """
    if informado is not None:
        natureza = dict(config.sinonimos_natureza).get(
            normalizar_texto(str(informado)))
        if natureza is None:
            raise ErroValidacao(f"natureza desconhecida: {informado!r}")
        return natureza, False
    futuro = data > referencia or (vencimento is not None and vencimento > referencia)
    if tipo_conta is TipoConta.CARTAO or futuro:
        return Natureza.PENDENTE, True
    return Natureza.PAGO, True


def _inteiro(bruto: object) -> int:
    if isinstance(bruto, int) and not isinstance(bruto, bool):
        return bruto
    if isinstance(bruto, str) and bruto.strip().isdigit():
        return int(bruto)
    raise ErroValidacao(f"número de parcela inválido: {bruto!r}")


def detectar_parcelamento(
    descricao: str, tipo_conta: TipoConta, numero: object, total: object,
    config: Configuracao,
) -> tuple[int | None, int | None]:
    """Campos estruturados têm prioridade; na dúvida, retorna (None, None)."""
    if numero is not None or total is not None:
        if numero is None or total is None:
            raise ErroValidacao("informe número e total de parcelas")
        n, t = _inteiro(numero), _inteiro(total)
        if not 1 <= n <= t:
            raise ErroValidacao(f"parcelamento inválido: {n}/{t}")
        return (n, t) if t > 1 else (None, None)

    achados = {
        (int(m[1]), int(m[2]))
        for padrao in config.padroes_parcela_explicita
        for m in re.finditer(padrao, descricao, re.IGNORECASE)
    }
    posicional = config.padrao_parcela_posicional
    if not achados and posicional and tipo_conta is TipoConta.CARTAO:
        if m := re.search(posicional, descricao):
            achados = {(int(m[1]), int(m[2]))}
    if len(achados) != 1:
        return None, None
    n, t = achados.pop()
    return (n, t) if 1 <= n <= t and t > 1 else (None, None)


def extrair_estabelecimento(descricao: str, informado: object,
                            config: Configuracao) -> str | None:
    """Usa o campo estruturado ou um padrão configurado; nunca adivinha."""
    if informado is not None:
        return str(informado).strip()
    for padrao in config.padroes_estabelecimento:
        if m := re.search(padrao, descricao):
            return m["estabelecimento"].strip() or None
    return None


def categorizar(descricao: str, estabelecimento: str | None,
                tipo: TipoLancamento, config: Configuracao) -> tuple[str, str]:
    """Retorna (categoria, origem)."""
    texto = normalizar_texto(f"{descricao} | {estabelecimento or ''}")
    for regra in config.regras_categoria:
        if regra.tipo not in (None, tipo):
            continue
        for termo in regra.termos:
            if re.search(rf"(?<!\w){re.escape(normalizar_texto(termo))}(?!\w)", texto):
                return regra.categoria, f"regra:{regra.nome}"
    return config.categoria_padrao, "padrao"
