"""Ações de escrita pendentes: propor -> (o humano decide) -> confirmar ou cancelar.

Sem LLM e sem terminal: o terminal (chat.py) e a futura API (FastAPI + PWA) usam
exatamente esta classe. O modelo só consegue PROPOR; confirmar e cancelar nunca
são ferramentas dele.

Estado de uma ação: pendente -> confirmada | cancelada | expirada | falhou.
A confirmação re-valida tudo no momento de gravar; se a prévia mudou (por
exemplo, apareceu uma duplicata), a ação é recusada e precisa ser proposta de novo.
"""
from __future__ import annotations

import hashlib
import uuid
from collections.abc import Callable, MutableMapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import tools_escrita
from database_writer import Escritor
from inception.validacao import erro_generico

CONFIRMACOES = frozenset({"s", "sim", "confirmar", "confirmo"})
TTL_PADRAO = timedelta(minutes=10)


def _erro(codigo: str, mensagem: str, campo: str | None = None) -> dict[str, Any]:
    return {"codigo": codigo, "campo": campo, "mensagem": mensagem}


def _agora() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class AcaoPendente:
    id: str
    operacao: str
    argumentos: dict[str, Any]
    previa: str                       # texto pronto para mostrar (sem a pergunta)
    linhas: list[tuple[str, str]]     # prévia de operações simples
    itens: list[dict[str, Any]]       # prévia estruturada de lotes
    avisos: list[str]
    alto_impacto: bool                # exige a palavra 'confirmar'
    criada_em: datetime
    expira_em: datetime
    origem: str = ""                  # agente que propôs
    estado: str = "pendente"
    hash_previa: str = ""

    def para_dict(self) -> dict[str, Any]:
        """Formato JSON para a API/PWA (os botões Confirmar e Cancelar usam o id)."""
        return {
            "id": self.id, "operacao": self.operacao, "estado": self.estado,
            "previa": self.previa, "linhas": [{"campo": c, "valor": v} for c, v in self.linhas],
            "itens": self.itens, "avisos": self.avisos, "alto_impacto": self.alto_impacto,
            "confirmacao_exigida": "confirmar" if self.alto_impacto else "s",
            "origem": self.origem, "criada_em": self.criada_em.isoformat(),
            "expira_em": self.expira_em.isoformat()}


@dataclass
class Resultado:
    ok: bool
    estado: str
    retorno: str | None = None
    erro: dict[str, Any] | None = None

    def para_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "estado": self.estado, "retorno": self.retorno,
                "erro": self.erro}


class GuardaDeAcoes:
    def __init__(self, escritor: Escritor,
                 armazem: MutableMapping[str, AcaoPendente] | None = None,
                 agora: Callable[[], datetime] = _agora,
                 ttl: timedelta = TTL_PADRAO) -> None:
        self.escritor, self._agora, self._ttl = escritor, agora, ttl
        # Em produção com vários processos, troque por um armazém compartilhado.
        self._armazem: MutableMapping[str, AcaoPendente] = (
            armazem if armazem is not None else {})

    # -- proposta: nenhuma gravação -------------------------------------------
    def propor(self, operacao: str, argumentos: dict[str, Any],
               origem: str = "") -> AcaoPendente:
        """Valida e monta a prévia. Levanta ErroEntrada/ValueError se for inválido."""
        plano = tools_escrita.preparar(self.escritor, operacao, argumentos)
        agora = self._agora()
        acao = AcaoPendente(
            id=uuid.uuid4().hex[:12], operacao=operacao, argumentos=dict(argumentos),
            previa=plano.resumo(), linhas=list(plano.linhas), itens=list(plano.itens),
            avisos=list(plano.avisos), alto_impacto=plano.alto_impacto,
            criada_em=agora, expira_em=agora + self._ttl, origem=origem,
            hash_previa=hashlib.sha256(plano.resumo().encode()).hexdigest())
        self._armazem[acao.id] = acao
        return acao

    def obter(self, acao_id: str) -> AcaoPendente | None:
        acao = self._armazem.get(acao_id)
        if acao and acao.estado == "pendente" and self._agora() > acao.expira_em:
            acao.estado = "expirada"
        return acao

    def pendentes(self) -> list[AcaoPendente]:
        achadas = [self.obter(i) for i in list(self._armazem)]
        return [a for a in achadas if a is not None and a.estado == "pendente"]

    # -- decisão humana --------------------------------------------------------
    @staticmethod
    def resposta_confirma(acao: AcaoPendente, texto: str) -> bool:
        """Terminal: 's' basta; ação de alto impacto exige a palavra 'confirmar'."""
        texto = texto.strip().lower()
        return texto == "confirmar" if acao.alto_impacto else texto in CONFIRMACOES

    def confirmar(self, acao_id: str, confirmacao: str = "s") -> Resultado:
        acao = self.obter(acao_id)
        if acao is None:
            return Resultado(False, "inexistente", erro=_erro(
                "acao_inexistente", "ação não encontrada", "acao_id"))
        if acao.estado != "pendente":
            return Resultado(False, acao.estado, erro=_erro(
                "acao_nao_pendente" if acao.estado != "expirada" else "acao_expirada",
                f"a ação está {acao.estado}; proponha novamente", "acao_id"))
        if not self.resposta_confirma(acao, confirmacao):
            return Resultado(False, "pendente", erro=_erro(
                "confirmacao_invalida",
                "digite 'confirmar' para esta ação de alto impacto" if acao.alto_impacto
                else "confirme com 's' ou cancele", "confirmacao"))
        try:  # re-valida com o banco de agora
            plano = tools_escrita.preparar(self.escritor, acao.operacao, acao.argumentos)
        except (ValueError, TypeError) as erro:
            acao.estado = "cancelada"
            return Resultado(False, "cancelada", erro=erro_generico(
                erro if isinstance(erro, ValueError) else ValueError("entrada inválida")))
        if hashlib.sha256(plano.resumo().encode()).hexdigest() != acao.hash_previa:
            acao.estado = "cancelada"
            return Resultado(False, "cancelada", erro=_erro(
                "previa_desatualizada",
                "os dados mudaram desde a prévia; peça de novo para ver a prévia atual"))
        try:
            retorno = self.escritor.gravar(plano)
        except Exception:  # a transação já foi desfeita; nada técnico vaza
            acao.estado = "falhou"
            return Resultado(False, "falhou", erro=_erro(
                "falha_ao_gravar", "não foi possível gravar; nada foi salvo"))
        acao.estado = "confirmada"
        return Resultado(True, "confirmada", retorno=retorno)

    def cancelar(self, acao_id: str) -> Resultado:
        acao = self.obter(acao_id)
        if acao is None:
            return Resultado(False, "inexistente", erro=_erro(
                "acao_inexistente", "ação não encontrada", "acao_id"))
        if acao.estado == "pendente":
            acao.estado = "cancelada"
        return Resultado(acao.estado == "cancelada", acao.estado)

