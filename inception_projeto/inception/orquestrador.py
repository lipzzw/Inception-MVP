"""Orquestrador: ponto único de entrada da conversa.

Decide QUEM responde (regras determinísticas primeiro; LLM só em caso de dúvida),
delega aos especialistas, junta as respostas e confere que nenhum valor foi
inventado. Não importa SDK de LLM: tudo que toca o modelo é injetado.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from .agentes import AGENTES
from .conversores import normalizar_texto
from .validacao import limpar

RODAPE_SIMULACAO = (
    "Esta é uma simulação baseada apenas nos valores informados no chat "
    "(ainda não salvo no banco). Se quiser registrar, chame o @diario "
    "(ele mostra a prévia e pede confirmação)."
)

LIMITE_MENSAGEM = 2000
MIN_ROTA = 2             # pontuação mínima para escolher um agente
SECUNDARIO_MIN = 3       # pontuação mínima para chamar um segundo agente
SECUNDARIO_RAZAO = 0.5   # ...e ao menos metade da pontuação do primeiro
MAX_AGENTES = 3
CONTINUACAO_MAX_PALAVRAS = 8
PRIORIDADE = ("diario", "habitos", "planejador")  # desempate

# (regex sobre texto sem acento, peso, é pedido de escrita?)
_P = tuple[str, int, bool]
PADROES: dict[str, tuple[_P, ...]] = {
    "diario": (
        (r"\b(gastei|comprei|paguei|recebi|entrou|transferi|devolveram|assinei)\b", 3, True),
        (r"\b(estorn\w*|devolu\w*|reembols\w*)", 3, True),
        (r"\b(regist(rar|re|ra|rei|rem)|lanc(a|ar|e|em|ei)|anot(a|ar|e|ei)|adicion(a|ar|e|ei)|inclu(i|ir|a))\b", 3, True),
        (r"\b(vence\w*|vencimento\w*|atrasad\w*|pendente\w*|a pagar|boleto\w*|fatura\w*)", 3, False),
        (r"\b(alerta\w*|anomali\w*|estranh\w*|duplicad\w*|cobranca\w*|cobrou|cobraram)", 3, False),
        (r"\b(apag\w*|exclu\w*|delet\w*|remov\w*|edit\w*|corrig\w*|cancel\w*|altera\w*)", 2, True),
        (r"^(?!.*\?).*\b(assinaturas?|recorrentes?|mensalidades?|contas?)\b.*\b\d+(?:[.,]\d{1,2})?\b", 3, True),
        (r"\b(hoje|ontem|amanha|essa semana|esta semana)\b", 1, False),
        (r"\b(cartao|salario)\b", 1, False),
    ),
    "habitos": (
        (r"\b(habito\w*|tendencia\w*|padrao|padroes|costum\w+|evolu\w+)", 3, False),
        (r"(mes passado|mes anterior|mes a mes|mensal\w*|compar\w+|versus|\bvs\b|em relacao)", 3, False),
        (r"\b(assinatura\w*|streaming|recorrente\w*)", 2, False),
        (r"(quanto (eu )?gast\w+|onde (eu )?gasto|gastos? (com|em|por|de)|por categoria|maiores? gastos?|categorias?)", 2, False),
        (r"\b(subiu|aumentou|caiu|diminuiu|vazamento\w*|media)\b", 2, False),
        (r"\b(recategoriz\w*|muda\w* (a )?categoria)", 3, True),
    ),
    "planejador": (
        (r"\b(orcamento\w*|meta\w*|objetivo\w*)", 3, False),
        (r"\b(sobra\w*|sobrou|economi[sz]\w*|poupar|poupanca|guardar|guardei|reserva\w*)", 3, False),
        (r"\b(simul\w+|projec\w+|planej\w+)|\bse eu\b|quanto (tempo|falta)|quando (consigo|chego)", 3, False),
        (r"\b(emprestimo\w*|financiamento\w*|consignado|divida\w*|parcela\w*|parcelad\w*)", 2, False),
        (r"\b(saldo|patrimonio|cortar|reduzir|limite)\b", 2, False),
        (r"\b(peguei|guardei|defin\w+|cri(ar|ei)|atualiz\w+)\b", 2, True),
    ),
}
_COMPILADOS = {a: tuple((re.compile(r, re.S), p, w) for r, p, w in lista)
               for a, lista in PADROES.items()}

_CONVERSA = re.compile(
    r"^(oi|ola|e ai|bom dia|boa tarde|boa noite|obrigad[oa]|valeu|ok|certo|tchau|beleza)[ !.]*$")
_AJUDA = re.compile(r"^(ajuda|help|o que (voce )?(faz|pode fazer)|como funciona)[ ?!.]*$")
_DESTRUTIVO = re.compile(r"\b(apag\w*|exclu\w*|delet\w*|remov\w*|cancel\w*)")
_ALVO = re.compile(r"(lancamento|compra|gasto|assinatura|conta|meta|orcamento|parcela|"
                   r"fatura|emprestimo|estorno|transferencia|recorrente|\d)")
_PREFIXO = re.compile(r"^@(\w+)\s*(.*)$", re.S)


@dataclass(frozen=True)
class Rota:
    agentes: tuple[str, ...] = ()
    escritores: frozenset[str] = frozenset()   # quem pode propor escrita neste turno
    origem: str = "regras"   # regras | forcado | continuacao | llm | empate | conversa | esclarecimento
    motivo: str = ""
    resposta: str | None = None  # resposta direta ou pergunta de esclarecimento
    mensagem: str = ""           # texto a entregar aos especialistas


@dataclass
class Resposta:
    texto: str
    fontes: list[Any] = field(default_factory=list)


@dataclass
class Saida:
    texto: str
    rota: Rota
    parciais: dict[str, str] = field(default_factory=dict)
    avisos: list[str] = field(default_factory=list)
    sintetizado: bool = False


Executor = Callable[[str, str, bool, str | None], Resposta]
Sintetizador = Callable[[str, dict[str, str]], str]
Classificador = Callable[[str, str | None], Mapping[str, Any] | None]


def ajuda() -> str:
    linhas = [f"  {n}: {a.descricao}" for n, a in AGENTES.items()]
    return ("Eu encaminho cada pedido ao especialista certo:\n" + "\n".join(linhas)
            + "\nPara falar direto com um deles, comece com @diario, @habitos ou "
              "@planejador, ou use /agente NOME (e /agente auto para voltar).")


def _sem_controle(texto: str) -> str:
    return "".join(c for c in texto if c in "\n\t" or unicodedata.category(c) not in
                   ("Cc", "Cf", "Cs")).strip()


def pontuar(texto_norm: str) -> tuple[dict[str, int], dict[str, int]]:
    """(pontuação total, pontuação de escrita) por agente."""
    total: dict[str, int] = {}
    escrita: dict[str, int] = {}
    for agente, padroes in _COMPILADOS.items():
        total[agente] = sum(p for r, p, _ in padroes if r.search(texto_norm))
        escrita[agente] = sum(p for r, p, w in padroes if w and r.search(texto_norm))
    return total, escrita


def _escritores(agentes: tuple[str, ...], escrita: dict[str, int]) -> frozenset[str]:
    """Só quem tem ferramentas de escrita E pedido de escrita; sozinho, sempre pode."""
    com_ferramenta = [a for a in agentes if AGENTES[a].escrita]
    if len(agentes) == 1:
        return frozenset(com_ferramenta)
    # vários agentes e nenhum sinal de escrita: turno somente de leitura
    return frozenset(a for a in com_ferramenta if escrita.get(a, 0) > 0)


def _montar(agentes: list[str], total: dict[str, int], escrita: dict[str, int],
            origem: str, motivo: str, mensagem: str) -> Rota:
    # quem escreve vai primeiro: assim as leituras seguintes já enxergam a gravação
    ordem = sorted(agentes, key=lambda a: (-escrita.get(a, 0), -total.get(a, 0),
                                           PRIORIDADE.index(a)))
    destino = tuple(ordem[:MAX_AGENTES])
    return Rota(destino, _escritores(destino, escrita), origem, motivo, None, mensagem)


def _esclarecer(pergunta: str, motivo: str, mensagem: str = "") -> Rota:
    return Rota((), frozenset(), "esclarecimento", motivo, pergunta, mensagem)


def rotear(texto: str, *, forcado: str | None = None, anterior: str | None = None,
           classificar: Classificador | None = None) -> Rota:
    """Escolhe os agentes. Nunca consulta o banco nem lê saídas de ferramentas."""
    texto = _sem_controle(str(texto))
    if len(texto) > LIMITE_MENSAGEM:
        return _esclarecer(f"Mensagem longa demais (máx. {LIMITE_MENSAGEM} caracteres). "
                           "Envie só o essencial.", "mensagem_longa")
    # 1) escolha explícita: @agente no início, ou modo fixo da sessão
    prefixo = _PREFIXO.match(texto)
    if prefixo:
        nome, resto = normalizar_texto(prefixo[1]), prefixo[2].strip()
        if nome not in AGENTES:
            return _esclarecer(f"Não conheço @{prefixo[1][:20]}. Use @diario, @habitos ou "
                               "@planejador.", "agente_desconhecido")
        if not resto:
            return _esclarecer(f"O que você quer perguntar ao @{nome}?", "sem_pedido")
        return Rota((nome,), _escritores((nome,), {}), "forcado",
                    "escolha explícita", None, resto)
    if forcado in AGENTES:
        return Rota((forcado,), _escritores((forcado,), {}), "forcado",
                    "modo fixo da sessão", None, texto)

    norm = normalizar_texto(texto)
    # 2) conversa e ajuda: resposta fixa, zero tokens
    if _AJUDA.match(norm):
        return Rota((), frozenset(), "conversa", "ajuda", ajuda(), texto)
    if _CONVERSA.match(norm):
        return Rota((), frozenset(), "conversa", "cumprimento",
                    "Olá! Posso ajudar com lançamentos, vencimentos, hábitos de gasto e "
                    "planejamento. Digite 'ajuda' para ver como funciona.", texto)
    # 3) ação destrutiva sem alvo claro: perguntar antes de qualquer coisa
    if _DESTRUTIVO.search(norm) and not _ALVO.search(norm):
        return _esclarecer("O que exatamente você quer apagar ou cancelar? Diga qual "
                           "lançamento, assinatura ou meta.", "destrutivo_sem_alvo", texto)

    total, escrita = pontuar(re.sub(r"@\w+", " ", norm))  # @nome solto não pontua
    ordem = sorted(total, key=lambda a: (-total[a], -escrita[a], PRIORIDADE.index(a)))
    topo, segundo = ordem[0], ordem[1]
    # 4) sem pista: continuação do assunto, depois LLM, depois pergunta
    if total[topo] < MIN_ROTA:
        if anterior in AGENTES and len(norm.split()) <= CONTINUACAO_MAX_PALAVRAS:
            return _montar([str(anterior)], total, escrita, "continuacao",
                           f"continuação do assunto com {anterior}", texto)
        return (_via_llm(texto, anterior, classificar, total, escrita)
                or _esclarecer(PERGUNTA_PADRAO, "ambiguo", texto))
    # 5) empate fraco: LLM, ou assume pela prioridade e avisa
    if ((total[topo], escrita[topo]) == (total[segundo], escrita[segundo])
            and total[segundo] < SECUNDARIO_MIN):  # a intenção de escrita desempata
        rota = _via_llm(texto, anterior, classificar, total, escrita)
        if rota and rota.agentes:
            return rota
        return _montar([topo], total, escrita, "empate",
                       f"empate entre {topo} e {segundo}; assumi {topo}", texto)
    # 6) um ou vários especialistas
    escolhidos = [topo] + [a for a in ordem[1:] if total[a] >= SECUNDARIO_MIN
                           and total[a] >= total[topo] * SECUNDARIO_RAZAO]
    motivo = "pedido com mais de um assunto" if len(escolhidos) > 1 else "palavras-chave"
    return _montar(escolhidos, total, escrita, "regras", motivo, texto)


PERGUNTA_PADRAO = ("Não entendi bem o pedido. É sobre lançamentos e vencimentos, hábitos "
                   "de gasto ou planejamento (orçamento, metas, sobra)?")


def _via_llm(texto: str, anterior: str | None, classificar: Classificador | None,
             total: dict[str, int], escrita: dict[str, int]) -> Rota | None:
    """Classificador LLM é opcional e sua saída é validada como dado não confiável.

    Devolve uma rota com agentes, uma pergunta de esclarecimento, ou None."""
    if classificar is not None:
        try:
            saida = classificar(texto, anterior)
        except Exception:
            saida = None
        if saida:
            nomes = saida.get("agentes")
            if (isinstance(nomes, list) and 1 <= len(nomes) <= MAX_AGENTES
                    and all(isinstance(n, str) and n in AGENTES for n in nomes)):
                return _montar(list(dict.fromkeys(nomes)), total, escrita, "llm",
                               "classificação por modelo", texto)
            if isinstance(saida.get("pergunta"), str) and saida["pergunta"].strip():
                return _esclarecer(limpar(saida["pergunta"], 200), "ambiguo", texto)
    return None


def descrever(rota: Rota) -> str:
    """Linha curta mostrada ao usuário: transparência sobre quem respondeu."""
    return f"→ {' + '.join(rota.agentes)} ({rota.motivo})"


# -- verificação de números ---------------------------------------------------
_COM_RS = re.compile(r"R\$\s*-?\s*(\d[\d.]*(?:,\d+)?)")
_VIRGULA = re.compile(r"(?<![\w.,])(\d{1,3}(?:\.\d{3})+|\d+),(\d{1,2})(?![\d,])")
_QUALQUER = re.compile(r"\d[\d.]*(?:,\d+)?")


def _decimal(token: str) -> Decimal | None:
    bruto = token.replace(".", "").replace(",", ".") if "," in token else token
    try:
        valor = Decimal(bruto)
    except InvalidOperation:
        return None
    return abs(valor).quantize(Decimal("0.01"))


def _decimal_br(token: str) -> Decimal | None:
    """Número escrito em português: '1.234' é mil duzentos e trinta e quatro."""
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", token):
        token = token.replace(".", "")
    return _decimal(token)


def _numeros_da_fonte(fonte: Any, saida: set[Decimal]) -> None:
    if isinstance(fonte, bool) or fonte is None:
        return
    if isinstance(fonte, (int, float, Decimal)):
        if (v := _decimal(str(fonte))) is not None:
            saida.add(v)
    elif isinstance(fonte, str):
        for token in _QUALQUER.findall(fonte):
            for variante in {token, token.replace(".", "")}:  # 1.234 pode ser milhar ou decimal
                if (v := _decimal(variante)) is not None:
                    saida.add(v)
    elif isinstance(fonte, Mapping):
        for chave, valor in fonte.items():
            _numeros_da_fonte(chave, saida)
            _numeros_da_fonte(valor, saida)
    elif isinstance(fonte, Iterable):
        for item in fonte:
            _numeros_da_fonte(item, saida)


def verificar_numeros(texto: str, fontes: Iterable[Any]) -> list[str]:
    """Valores monetários/decimais do texto que NÃO aparecem nas fontes.

    Só confere o que parece dinheiro ou percentual (com 'R$' ou vírgula decimal);
    inteiros soltos (dias, quantidades) não entram. Fontes = resultados de
    ferramentas, mensagem do usuário e demais textos já confiáveis.
    """
    permitidos: set[Decimal] = set()
    _numeros_da_fonte(list(fontes), permitidos)
    achados: dict[str, Decimal] = {}
    for m in _COM_RS.finditer(texto):
        if (v := _decimal_br(m[1])) is not None:
            achados.setdefault(f"R$ {m[1]}", v)
    for m in _VIRGULA.finditer(_COM_RS.sub(" ", texto)):  # sem contar duas vezes
        if (v := _decimal(f"{m[1]},{m[2]}")) is not None:
            achados.setdefault(f"{m[1]},{m[2]}", v)
    return [rotulo for rotulo, v in achados.items() if v not in permitidos]


# -- orquestrador -------------------------------------------------------------
_FOCO = ("Neste turno há mais de um especialista: responda SOMENTE à parte do seu "
         "papel e não repita o que cabe aos outros.")


class Orquestrador:
    def __init__(self, executar: Executor, sintetizar: Sintetizador | None = None,
                 classificar: Classificador | None = None,
                 forcado: str | None = None) -> None:
        self._executar, self._sintetizar, self._classificar = executar, sintetizar, classificar
        self.forcado = forcado
        self.ultimo: str | None = None

    def tratar(self, texto: str) -> Saida:
        rota = rotear(texto, forcado=self.forcado, anterior=self.ultimo,
                      classificar=self._classificar)
        if not rota.agentes:  # conversa, ajuda ou pergunta de esclarecimento
            return Saida(rota.resposta or "", rota)
        parciais: dict[str, str] = {}
        avisos: list[str] = []
        erros: list[Exception] = []
        for agente in rota.agentes:
            foco = _FOCO if len(rota.agentes) > 1 else None
            try:
                resposta = self._executar(agente, rota.mensagem, agente in rota.escritores, foco)
            except Exception as erro:
                if len(rota.agentes) == 1:
                    raise
                erros.append(erro)
                avisos.append(f"o agente {agente} não respondeu ({type(erro).__name__})")
                continue
            parciais[agente] = resposta.texto
        if not parciais:
            raise erros[0]
        self.ultimo = rota.agentes[0]
        if len(parciais) == 1:
            return Saida(next(iter(parciais.values())), rota, parciais, avisos)
        texto, sintetizado = self._juntar(rota.mensagem, parciais, avisos)
        return Saida(texto, rota, parciais, avisos, sintetizado)

    def _juntar(self, pergunta: str, parciais: dict[str, str],
                avisos: list[str]) -> tuple[str, bool]:
        if self._sintetizar is not None:
            try:
                texto = self._sintetizar(pergunta, parciais)
                if texto.strip() and not verificar_numeros(texto, parciais.values()):
                    return texto, True
                avisos.append("síntese descartada: valores não conferem com os especialistas")
            except Exception as erro:
                avisos.append(f"síntese indisponível ({type(erro).__name__})")
        return "\n\n".join(f"── {a.capitalize()} ──\n{t}" for a, t in parciais.items()), False
