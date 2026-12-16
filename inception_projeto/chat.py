"""Chat do Inception com leitura e escrita em linguagem natural (Gemini).

pip install google-genai     |  variável de ambiente GEMINI_API_KEY
Uso: python chat.py inception.db [diario|habitos|planejador] [--auto-confirm]

No nível gratuito o Google pode usar e revisar o que você digita e o que as
ferramentas retornam. Use dados fictícios.
"""
from __future__ import annotations

import argparse
import os
import time
from collections.abc import Callable
from datetime import date
from typing import Any

from google import genai
from google.genai import errors, types

import tools_escrita
from database_writer import Escritor
from db_setup import migrar
from inception.agentes import AGENTES, Agente
from inception.analises import Analises
from rag.config import build_manager, load_env
from rag.manager import DEFINICAO_MEMORIA, MemoryManager

MODELOS = (os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite"),
           os.environ.get("GEMINI_MODEL_RESERVA", "gemini-3.8-flash"))
MAX_PASSOS = 8
MAX_HISTORICO = 20  # curto prazo: últimos 10 turnos
TEMPORARIOS = (429, 500, 502, 503, 504)
SIM = {"sim", "s", "confirmar", "confirmo", "ok"}


def gerar(cliente: Any, modelo: str, **kwargs: Any) -> Any:
    """Até 3 tentativas no modelo, com espera de 1s e 2s, em 429 ou 5xx."""
    for tentativa in range(3):
        try:
            return cliente.models.generate_content(model=modelo, **kwargs)
        except errors.APIError as erro:
            if erro.code not in TEMPORARIOS or tentativa == 2:
                if erro.code in TEMPORARIOS:
                    print(f"({modelo} indisponível)")
                raise
            time.sleep(2 ** tentativa)


def executar_escrita(escritor: Escritor, nome: str, args: dict[str, Any],
                     auto: bool, perguntar: Callable[[str], str]) -> dict[str, Any]:
    """A trava de segurança: quem confirma é o usuário, nunca o modelo."""
    try:
        plano = tools_escrita.preparar(escritor, nome, args)
    except (TypeError, ValueError) as erro:
        return {"status": "falta_informacao", "detalhe": str(erro)}
    except Exception:  # erro interno: nada técnico vai para o modelo
        return {"status": "erro", "detalhe": "falha interna ao preparar o registro"}
    print(f"\nConfira antes de gravar:\n{plano.resumo()}")
    resposta = "sim" if auto else perguntar("Confirmar? (sim/cancelar): ").strip()
    if resposta.lower() not in SIM:
        print("✖ Nada foi gravado.")
        return {"status": "cancelado", "usuario_disse": resposta}
    try:
        retorno = escritor.gravar(plano)
    except Exception:  # a transação já foi desfeita
        print("✖ Falha ao gravar; nada foi salvo.")
        return {"status": "erro", "detalhe": "falha ao gravar; nenhuma alteração foi feita"}
    print(f"✔ Gravado. {retorno}")  # impresso mesmo se a API falhar depois
    return {"status": "gravado", "retorno": retorno}


def contexto_memoria(memoria: MemoryManager | None, pergunta: str, agente: str) -> str:
    """Falha na memória nunca derruba o chat."""
    if memoria is None:
        return ""
    try:
        return memoria.build_context(pergunta, agente)
    except Exception as erro:
        print(f"(memória indisponível: {type(erro).__name__})")
        return ""


def salvar_memoria(memoria: MemoryManager, args: dict[str, Any],
                   agente: str) -> dict[str, Any]:
    try:
        saida = memoria.run_tool(args, agente)
    except Exception as erro:
        print(f"(não salvei a memória: {type(erro).__name__})")
        return {"status": "erro"}
    if saida["conteudo"]:
        print(f"🧠 Memória {saida['status']}: {saida['conteudo']}")
    return saida


def _turno(modelo: str, gravados: list[str], cliente: Any, agente: Agente,
           analises: Analises, escritor: Escritor, historico: list[Any],
           pergunta: str, auto: bool, perguntar: Callable[[str], str],
           memoria: MemoryManager | None, contexto: str) -> str:
    definicoes = agente.definicoes() + tools_escrita.DEFINICOES
    if memoria is not None:
        definicoes.append(DEFINICAO_MEMORIA)
    config = types.GenerateContentConfig(
        system_instruction=(
            f"{agente.prompt_sistema} Hoje é {date.today().isoformat()}. "
            + ("Ao surgir preferência, motivo de gasto, contexto de meta ou restrição "
               "relevante, chame registrar_memoria_contextual. " if memoria else "")
            + f"\n{contexto}"),
        tools=[types.Tool(function_declarations=[
            types.FunctionDeclaration(
                name=d["name"], description=d["description"],
                parameters_json_schema=d["input_schema"]) for d in definicoes])])
    turno = [*historico, types.Content(role="user",
                                       parts=[types.Part(text=pergunta)])]
    texto = ""
    try:
        for _ in range(MAX_PASSOS):
            resposta = gerar(cliente, modelo, contents=turno, config=config)
            if not resposta.candidates or not resposta.candidates[0].content:
                raise RuntimeError("o modelo não devolveu conteúdo")
            turno.append(resposta.candidates[0].content)
            if not resposta.function_calls:
                texto = resposta.text or ""
                return texto
            partes = []
            for c in resposta.function_calls:
                nome, args = c.name or "", dict(c.args or {})
                if memoria is not None and nome == DEFINICAO_MEMORIA["name"]:
                    saida = salvar_memoria(memoria, args, agente.nome)
                elif nome in tools_escrita.NOMES_ESCRITA:
                    saida = executar_escrita(escritor, nome, args, auto, perguntar)
                    if saida["status"] == "gravado":
                        gravados.append(f"{nome} {args}")
                else:
                    saida = agente.executar(analises, nome, args)
                partes.append(types.Part(function_response=types.FunctionResponse(
                    id=c.id, name=nome, response={"resultado": saida})))
            turno.append(types.Content(role="user", parts=partes))
        raise RuntimeError("limite de chamadas de ferramentas atingido")
    finally:
        # Guarda só o texto entre turnos, e sempre lembra do que foi gravado.
        nota = f"\n[Já gravado neste turno: {gravados}]" if gravados else ""
        if texto or nota:
            historico.append(types.Content(role="user", parts=[types.Part(text=pergunta)]))
            historico.append(types.Content(
                role="model", parts=[types.Part(text=(texto or "Feito.") + nota)]))


def responder(cliente: Any, agente: Agente, analises: Analises, escritor: Escritor,
              historico: list[Any], pergunta: str, auto: bool = False,
              perguntar: Callable[[str], str] = input,
              memoria: MemoryManager | None = None) -> str:
    """Se um modelo cair, refaz o turno com o próximo, desde que nada tenha
    sido gravado (assim um registro nunca é repetido)."""
    gravados: list[str] = []
    contexto = contexto_memoria(memoria, pergunta, agente.nome)
    for posicao, modelo in enumerate(MODELOS):
        try:
            return _turno(modelo, gravados, cliente, agente, analises, escritor,
                          historico, pergunta, auto, perguntar, memoria, contexto)
        except errors.APIError as erro:
            trocavel = erro.code in (*TEMPORARIOS, 404)  # 404: modelo retirado
            if not trocavel or gravados or posicao == len(MODELOS) - 1:
                raise
            print(f"Tentando com {MODELOS[posicao + 1]}...")
    raise RuntimeError("nenhum modelo configurado")


def main() -> None:
    parser = argparse.ArgumentParser(description="Inception")
    parser.add_argument("banco")
    parser.add_argument("agente", nargs="?", default="diario", choices=AGENTES)
    parser.add_argument("--auto-confirm", action="store_true",
                        help="grava sem perguntar (só para testes)")
    opcoes = parser.parse_args()
    load_env()

    migrar(opcoes.banco)
    cliente = genai.Client()
    analises, escritor = Analises(opcoes.banco), Escritor(opcoes.banco)
    historico: list[Any] = []
    memoria: MemoryManager | None = None
    try:
        memoria = build_manager(opcoes.banco)
        memoria.cleanup()
        if antigas := len(memoria.outdated()):
            print(f"{antigas} memória(s) de outro modelo: rode reindex_memories.py")
    except Exception as erro:
        print(f"(memória desativada: {type(erro).__name__})")
    print(f"Agente {opcoes.agente}. /memorias lista, /esquecer ID apaga. "
          "Linha vazia para sair.")
    while pergunta := input("\nVocê: ").strip():
        if pergunta.startswith("/"):
            comando, _, alvo = pergunta.partition(" ")
            if memoria and comando == "/memorias":
                for m in memoria.list_memories():
                    print(f"  {m.id[:8]}  até {m.expires_at:%d/%m/%Y}  {m.content}")
            elif memoria and comando == "/esquecer":
                print("Apagada." if memoria.forget(alvo.strip()) else "ID não encontrado.")
            else:
                print("Comando indisponível.")
            continue
        del historico[:-MAX_HISTORICO]
        try:
            escritor.hoje = date.today()
            print("\nInception:", responder(
                cliente, AGENTES[opcoes.agente], analises, escritor, historico,
                pergunta, opcoes.auto_confirm, memoria=memoria))
        except (errors.APIError, RuntimeError) as erro:
            print(f"Erro na API ({getattr(erro, 'code', '')}). Se apareceu '✔ Gravado', não repita o registro.")


if __name__ == "__main__":
    main()
