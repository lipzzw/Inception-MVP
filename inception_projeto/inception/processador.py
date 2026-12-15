"""Orquestra adaptação, validação, regras e persistência."""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any

from . import regras
from .config import CONFIG_PADRAO, Configuracao
from .conversores import ErroValidacao, converter_data, converter_valor, normalizar_texto
from .fontes import DICIONARIO_PADRAO, PerfilFonte
from .identidade import gerar_id
from .modelos import ORIGEM_USUARIO, Lancamento, Natureza, TipoConta
from .repositorio import Repositorio


@dataclass(frozen=True)
class ErroProcessamento:
    indice: int
    mensagem: str


@dataclass
class ResultadoProcessamento:
    lancamentos: list[Lancamento] = field(default_factory=list)
    erros: list[ErroProcessamento] = field(default_factory=list)
    novos: int = 0
    existentes: int = 0


def _normalizar(dados: Mapping[str, Any], perfil: PerfilFonte,
                referencia: date, config: Configuracao,
                ocorrencias: Counter[str]) -> Lancamento:
    for campo in ("data", "descricao", "valor", "conta_ou_cartao", "tipo_conta"):
        if dados[campo] is None:
            raise ErroValidacao(f"campo obrigatório ausente: {campo}")
    descricao = dados["descricao"]
    if not isinstance(descricao, str):
        raise ErroValidacao("descricao deve ser texto")
    try:
        tipo_conta = TipoConta(normalizar_texto(str(dados["tipo_conta"])))
    except ValueError as erro:
        raise ErroValidacao("tipo_conta deve ser 'conta' ou 'cartao'") from erro

    conta = str(dados["conta_ou_cartao"]).strip()
    data = converter_data(dados["data"])
    vencimento = (None if dados["data_vencimento"] is None else
                  converter_data(dados["data_vencimento"], "data_vencimento"))
    if vencimento is not None and tipo_conta is not TipoConta.CARTAO:
        raise ErroValidacao("data_vencimento só se aplica a cartão")
    valor = converter_valor(dados["valor"], perfil.separador_decimal)
    tipo = regras.definir_tipo(valor, tipo_conta, dados["tipo"], config)
    natureza, inferida = regras.definir_natureza(
        data, vencimento, tipo_conta, dados["natureza"], referencia, config)
    numero, total = regras.detectar_parcelamento(
        descricao, tipo_conta, dados["numero_parcela"],
        dados["total_parcelas"], config)
    estabelecimento = regras.extrair_estabelecimento(
        descricao, dados["estabelecimento"], config)

    categoria, origem = regras.categorizar(descricao, estabelecimento, tipo, config)
    if dados["categoria"] is not None:  # categoria vinda da fonte
        categoria = str(dados["categoria"]).strip().lower()
        if categoria not in config.categorias_validas:
            raise ErroValidacao(f"categoria desconhecida: {categoria!r}")
        origem = f"fonte:{perfil.nome}"

    if dados["id_externo"] is not None:  # ex.: FITID do OFX
        id_lancamento = gerar_id("externo", conta, dados["id_externo"])
    else:
        # Natureza, categoria e vencimento ficam de fora porque podem mudar.
        base = gerar_id(conta, data, descricao, abs(valor), tipo.value, numero, total)
        id_lancamento = gerar_id(base, ocorrencias[base])
        ocorrencias[base] += 1  # duas compras idênticas no mesmo lote

    return Lancamento(
        id_lancamento=id_lancamento, data=data, descricao=descricao,
        valor=abs(valor), tipo=tipo, categoria=categoria,
        categoria_origem=origem, conta_ou_cartao=conta, tipo_conta=tipo_conta,
        natureza=natureza, natureza_inferida=inferida,
        data_vencimento=vencimento, numero_parcela=numero,
        total_parcelas=total, estabelecimento=estabelecimento,
    )


def _mesclar(antigo: Lancamento, novo: Lancamento) -> Lancamento:
    """Atualiza um lançamento reprocessado sem perder o que já se sabia."""
    if antigo.categoria_origem == ORIGEM_USUARIO:
        novo = replace(novo, categoria=antigo.categoria,
                       categoria_origem=ORIGEM_USUARIO)
    if antigo.natureza is Natureza.PAGO and novo.natureza_inferida:
        novo = replace(novo, natureza=antigo.natureza,
                       natureza_inferida=antigo.natureza_inferida)
    return replace(
        novo,
        historico_categoria=antigo.historico_categoria,
        data_vencimento=novo.data_vencimento or antigo.data_vencimento,
        estabelecimento=novo.estabelecimento or antigo.estabelecimento,
    )


def processar_lancamentos(
    brutos: Iterable[Mapping[str, Any]],
    repositorio: Repositorio,
    *,
    perfil: PerfilFonte = DICIONARIO_PADRAO,
    data_referencia: date | None = None,
    config: Configuracao = CONFIG_PADRAO,
) -> ResultadoProcessamento:
    """Normaliza e persiste um lote. Um item inválido não derruba os demais."""
    referencia = data_referencia or date.today()
    ocorrencias: Counter[str] = Counter()
    resultado = ResultadoProcessamento()
    salvar: dict[str, Lancamento] = {}

    for indice, bruto in enumerate(brutos):
        try:
            item = _normalizar(perfil.adaptar(bruto), perfil, referencia,
                               config, ocorrencias)
        except ErroValidacao as erro:
            resultado.erros.append(ErroProcessamento(indice, str(erro)))
            continue
        antigo = salvar.get(item.id_lancamento) or repositorio.obter(item.id_lancamento)
        if antigo:
            item = _mesclar(antigo, item)
            resultado.existentes += 1
        else:
            resultado.novos += 1
        salvar[item.id_lancamento] = item

    repositorio.salvar(salvar.values())
    resultado.lancamentos = list(salvar.values())
    return resultado
