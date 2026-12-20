from __future__ import annotations

import os
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

from acoes import GuardaDeAcoes
from database_writer import Escritor
from inception.agentes import AGENTES
from inception.analises import Analises
from inception.orquestrador import Orquestrador
from nucleo import (
    MAX_HISTORICO,
    classificar_llm,
    responder_especialista,
    sintetizar_llm,
)
from rag.manager import MemoryManager

DB_PATH = Path(os.getenv("INCEPTION_DB_PATH", "inception.db"))
API_TOKEN = os.getenv("INCEPTION_API_TOKEN", "")
ALLOWED_ORIGINS = os.getenv("INCEPTION_CORS_ORIGINS", "*").split(",")

AgenteTipo = Literal["orquestrador", "diario", "habitos", "planejador"]

app = FastAPI(title="Inception API", version="0.5.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)

# Dependências compartilhadas (inicializadas na primeira chamada ou no startup)
_analises = Analises(DB_PATH)
_escritor = Escritor(DB_PATH)
_cliente: genai.Client | None = None
_memoria: MemoryManager | None = None

# Estado em memória por sessão (MVP)
_SESSOES: dict[str, dict[str, Any]] = {}


def _obter_cliente() -> genai.Client:
    global _cliente
    if _cliente is None:
        _cliente = genai.Client()  # usa GEMINI_API_KEY do ambiente
    return _cliente


def _obter_sessao(session_id: str) -> dict[str, Any]:
    if session_id not in _SESSOES:
        _SESSOES[session_id] = {
            "historico": [],
            "guarda": GuardaDeAcoes(_escritor),
            "ultimo_agente": None,
        }
    return _SESSOES[session_id]


def verificar_token(
    authorization: Annotated[str | None, Header()] = None,
) -> None:
    if not API_TOKEN:
        return  # ambiente local sem token configurado
    if authorization != f"Bearer {API_TOKEN}":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "codigo": "NAO_AUTORIZADO",
                "campo": "Authorization",
                "mensagem": "Token inválido ou ausente.",
            },
        )


class ChatRequest(BaseModel):
    session_id: str = Field(..., min_length=1, max_length=100)
    mensagem: str = Field(..., min_length=1, max_length=4000)
    agente: AgenteTipo = "orquestrador"


class ConfirmarRequest(BaseModel):
    session_id: str = Field(..., min_length=1, max_length=100)
    acao_id: str = Field(..., min_length=1, max_length=100)
    confirmar: bool


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {"ok": True, "service": "inception-api", "version": "0.5.0"}


@app.post("/api/chat", dependencies=[Depends(verificar_token)])
def chat(payload: ChatRequest) -> dict[str, Any]:
    sessao = _obter_sessao(payload.session_id)
    guarda: GuardaDeAcoes = sessao["guarda"]
    historico: list[Any] = sessao["historico"]
    cliente = _obter_cliente()

    def _sem_terminal(_: str) -> str:
        raise RuntimeError("confirmação via terminal indisponível no modo API")

    gravados: list[str] = []

    def executor(
        nome_agente: str,
        msg: str,
        permitir_escrita: bool,
        foco: str | None,
    ) -> Any:
        return responder_especialista(
            cliente=cliente,
            agente=AGENTES[nome_agente],
            analises=_analises,
            escritor=_escritor,
            historico=historico[-MAX_HISTORICO:],
            pergunta=msg,
            gravados=gravados,
            auto=False,
            perguntar=_sem_terminal,
            memoria=_memoria,
            permitir_escrita=permitir_escrita,
            foco=foco,
            guarda=guarda,
            diferir=True,  # não pergunta no terminal; cria ação pendente
        )

    try:
        if payload.agente == "orquestrador":
            orq = Orquestrador(
                executor,
                classificar=lambda txt, ant: classificar_llm(cliente, txt, ant),
                sintetizar=lambda txt, parciais: sintetizar_llm(cliente, txt, parciais),
            )
            orq.ultimo = sessao["ultimo_agente"]
            saida = orq.tratar(payload.mensagem)
            texto_resposta = saida.texto
            agentes_usados = list(saida.rota.agentes)
            if agentes_usados:
                sessao["ultimo_agente"] = agentes_usados[-1]
        else:
            resp = executor(payload.agente, payload.mensagem, True, None)
            texto_resposta = resp.texto
            agentes_usados = [payload.agente]
            sessao["ultimo_agente"] = payload.agente
        
        historico.append(types.Content(role="user", parts=[types.Part(text=payload.mensagem)]))
        historico.append(types.Content(role="model", parts=[types.Part(text=texto_resposta)]))
        
        pendentes = guarda.pendentes()
        acao_pendente: dict[str, Any] | None = None
        if pendentes:
            acao = pendentes[0]
            acao_pendente = {
                "id": acao.id,
                "resumo": acao.previa,
                "alto_impacto": acao.alto_impacto,
                "detalhes": acao.para_dict(),
            }

        return {
            "ok": True,
            "session_id": payload.session_id,
            "resposta": texto_resposta,
            "agentes_usados": agentes_usados,
            "premissas": {},
            "acao_pendente": acao_pendente,
        }
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "codigo": "ERRO_INTERNO",
                "campo": "chat",
                "mensagem": "Não foi possível processar a mensagem no momento.",
            },
        ) from None


@app.post("/api/confirmar", dependencies=[Depends(verificar_token)])
def confirmar(payload: ConfirmarRequest) -> dict[str, Any]:
    sessao = _obter_sessao(payload.session_id)
    guarda: GuardaDeAcoes = sessao["guarda"]

    if not payload.confirmar:
        guarda.cancelar(payload.acao_id)
        return {
            "ok": True,
            "status": "cancelado",
            "mensagem": "Operação cancelada. Nada foi gravado no banco.",
        }

    # Para ações de alto impacto o guarda exige literalmente "confirmar"
    pendente = next((a for a in guarda.pendentes() if a.id == payload.acao_id), None)
    if pendente is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "codigo": "ACAO_NAO_ENCONTRADA",
                "campo": "acao_id",
                "mensagem": "Nenhuma proposta pendente encontrada para esta sessão.",
            },
        )

    palavra = "confirmar" if pendente.alto_impacto else "s"
    resultado = guarda.confirmar(payload.acao_id, palavra)
    if not resultado.ok:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=resultado.erro or {
                "codigo": "ERRO_CONFIRMACAO",
                "campo": "confirmar",
                "mensagem": "Não foi possível confirmar a operação.",
            },
        )
    return {
        "ok": True,
        "status": "confirmado",
        "retorno": resultado.retorno,
    }


@app.get("/api/memorias", dependencies=[Depends(verificar_token)])
def listar_memorias() -> dict[str, Any]:
    if _memoria is None:
        return {"ok": True, "contagem": 0, "itens": []}
    itens = _memoria.list_memories() if hasattr(_memoria, "list_memories") else []
    return {"ok": True, "contagem": len(itens), "itens": itens}


@app.delete("/api/memorias/{memoria_id}", dependencies=[Depends(verificar_token)])
def esquecer_memoria(memoria_id: int) -> dict[str, Any]:
    if _memoria is None:
        return {
            "ok": False,
            "erro": {
                "codigo": "RAG_DESATIVADO",
                "campo": None,
                "mensagem": "Memória RAG não configurada.",
            },
        }
    if hasattr(_memoria, "forget"):
        _memoria.forget(memoria_id)
    return {"ok": True, "removido_id": memoria_id}


static_dir = Path(__file__).parent / "static"
if static_dir.exists():
    app.mount("/", StaticFiles(directory=str(static_dir), html=True), name="static")
