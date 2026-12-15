"""Chat do Inception com leitura, escrita e RAG de médio prazo (Gemini).

pip install google-genai numpy     |  variável de ambiente GEMINI_API_KEY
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
from rag import embeddings as rag_embeddings
from rag.manager import MemoryManager, RagSettings
from rag.store_sqlite import SQLiteVectorStore

MODELOS = (
    os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite"),
    os.environ.get("GEMINI_MODEL_RESERVA", "gemini-3.8-flash"),
)
MAX_PASSOS = 8
TEMPORARIOS = (429, 500, 502, 503, 504)
SIM = {"sim", "s", "confirmar", "confirmo", "ok"}

TOOL_MEMORIA_NOME = "registrar_memoria_contextual"
TOOL_MEMORIA_DEF = {
    "name": TOOL_MEMORIA_NOME,
    "description": (
        "Salva uma memória qualitativa de médio prazo (30 a 90 dias) sobre preferências, "
        "restrições temporárias, planos informais ou justificativas de gastos do usuário. "
        "Não use para registrar transações numéricas, parcelas ou saldos."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "conteudo": {
                "type": "string",
                "description": "Resumo claro e objetivo do fato ou preferência do usuário.",
            },
            "categoria": {
                "type": "string",
                "description": "Categoria: preferencia, restricao, meta_contexto ou justificativa.",
            },
            "dias_validade": {
                "type": "integer",
                "description": "Validade em dias (padrão 60, entre 15 e 90).",
            },
            "importancia": {
                "type": "integer",
                "description": "Peso de 1 a 5 (padrão 3).",
            },
        },
        "required": ["conteudo"],
    },
}


def criar_memoria(banco: str, cliente: Any) -> MemoryManager:
    """Inicializa o MemoryManager no mesmo SQLite usando embeddings do Gemini."""
    store = SQLiteVectorStore(banco)
    # Usa GeminiEmbeddingProvider se existir em rag/embeddings.py; senão HashEmbeddingProvider
    provider_cls = getattr(rag_embeddings, "GeminiEmbeddingProvider", None)
    if provider_cls is not None:
        try:
            embedder = provider_cls(client=cliente)
        except TypeError:
            embedder = provider_cls(cliente)
    else:
        embedder = rag_embeddings.HashEmbeddingProvider()
    return MemoryManager(store=store, embedder=embedder, settings=RagSettings())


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


def executar_escrita(
    escritor: Escritor,
    nome: str,
    args: dict[str, Any],
    auto: bool,
    perguntar: Callable[[str], str],
) -> dict[str, Any]:
    """A trava de segurança: quem confirma é o usuário, nunca o modelo."""
    try:
        plano = tools_escrita.preparar(escritor, nome, args)
    except (TypeError, ValueError) as erro:
        return {"status": "falta_informacao", "detalhe": str(erro)}
    print(f"\nConfira antes de gravar:\n{plano.resumo()}")
    resposta = "sim" if auto else perguntar("Confirmar? (sim/cancelar): ").strip()
    if resposta.lower() not in SIM:
        print("✖ Nada foi gravado.")
        return {"status": "cancelado", "usuario_disse": resposta}
    try:
        retorno = escritor.gravar(plano)
    except Exception as erro:  # a transação já foi desfeita
        print(f"✖ Falha: {erro}")
        return {"status": "erro", "detalhe": str(erro)}
    print(f"✔ Gravado. {retorno}")  # impresso mesmo se a API falhar depois
    return {"status": "gravado", "retorno": retorno}


def executar_memoria(
    memoria: MemoryManager | None,
    nome_agente: str,
    args: dict[str, Any],
) -> dict[str, Any]:
    """Salva contexto qualitativo no RAG de médio prazo."""
    if memoria is None:
        return {"status": "indisponivel"}
    conteudo = str(args.get("conteudo", "")).strip()
    if not conteudo:
        return {"status": "ignorado", "detalhe": "conteúdo vazio"}
    categoria = str(args.get("categoria", "preferencia"))
    dias = int(args.get("dias_validade", 60))
    importancia = int(args.get("importancia", 3))

    # Chama o método de salvamento disponível no MemoryManager
    if hasattr(memoria, "memorizar"):
        memoria.memorizar(
            conteudo,
            categoria=categoria,
            agente=nome_agente,
            dias_validade=dias,
            importancia=importancia,
        )
    elif hasattr(memoria, "adicionar"):
        memoria.adicionar(
            conteudo,
            categoria=categoria,
            agente=nome_agente,
            dias_validade=dias,
            importancia=importancia,
        )
    print(f"🧠 Memória de médio prazo salva: {conteudo}")
    return {"status": "salvo", "conteudo": conteudo}


def buscar_contexto_rag(
    memoria: MemoryManager | None,
    pergunta: str,
    nome_agente: str,
) -> str:
    """Recupera memórias relevantes sem interromper o chat se houver falha."""
    if memoria is None:
        return ""
    try:
        if hasattr(memoria, "formatar_contexto"):
            return memoria.formatar_contexto(pergunta, agente=nome_agente) or ""
        if hasattr(memoria, "recuperar"):
            itens = memoria.recuperar(pergunta, agente=nome_agente)
            if not itens:
                return ""
            linhas = [f"- {getattr(i, 'conteudo', str(i))}" for i in itens]
            return "Memórias de médio prazo relevantes:\n" + "\n".join(linhas)
    except Exception as erro:
        print(f"(aviso RAG: {erro})")
    return ""


def _turno(
    modelo: str,
    gravados: list[str],
    cliente: Any,
    agente: Agente,
    nome_agente: str,
    analises: Analises,
    escritor: Escritor,
    memoria: MemoryManager | None,
    historico: list[Any],
    pergunta: str,
    auto: bool = False,
    perguntar: Callable[[str], str] = input,
) -> str:
    definicoes = agente.definicoes() + tools_escrita.DEFINICOES + [TOOL_MEMORIA_DEF]
    contexto_rag = buscar_contexto_rag(memoria, pergunta, nome_agente)
    instrucao_sistema = (
        f"{agente.prompt_sistema} Hoje é {date.today().isoformat()}.\n"
        "Use as ferramentas SQL para números exatos. Quando o usuário expressar uma preferência, "
        "restrição temporária ou plano financeiro qualitativo, salve com registrar_memoria_contextual."
    )
    if contexto_rag:
        instrucao_sistema += f"\n\n{contexto_rag}"

    config = types.GenerateContentConfig(
        system_instruction=instrucao_sistema,
        tools=[
            types.Tool(
                function_declarations=[
                    types.FunctionDeclaration(
                        name=d["name"],
                        description=d["description"],
                        parameters_json_schema=d["input_schema"],
                    )
                    for d in definicoes
                ]
            )
        ],
    )
    turno = [*historico, types.Content(role="user", parts=[types.Part(text=pergunta)])]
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
                if nome in tools_escrita.NOMES_ESCRITA:
                    saida = executar_escrita(escritor, nome, args, auto, perguntar)
                    if saida["status"] == "gravado":
                        gravados.append(f"{nome} {args}")
                elif nome == TOOL_MEMORIA_NOME:
                    saida = executar_memoria(memoria, nome_agente, args)
                else:
                    saida = agente.executar(analises, nome, args)
                partes.append(
                    types.Part(
                        function_response=types.FunctionResponse(
                            id=c.id, name=nome, response={"resultado": saida}
                        )
                    )
                )
            turno.append(types.Content(role="user", parts=partes))
        raise RuntimeError("limite de chamadas de ferramentas atingido")
    finally:
        # Guarda só o texto entre turnos, e sempre lembra do que foi gravado.
        nota = f"\n[Já gravado neste turno: {gravados}]" if gravados else ""
        if texto or nota:
            historico.append(types.Content(role="user", parts=[types.Part(text=pergunta)]))
            historico.append(
                types.Content(role="model", parts=[types.Part(text=(texto or "Feito.") + nota)])
            )


def responder(
    cliente: Any,
    agente: Agente,
    nome_agente: str,
    analises: Analises,
    escritor: Escritor,
    memoria: MemoryManager | None,
    historico: list[Any],
    pergunta: str,
    auto: bool = False,
    perguntar: Callable[[str], str] = input,
) -> str:
    """Se um modelo cair, refaz o turno com o próximo, desde que nada tenha
    sido gravado (assim um registro nunca é repetido)."""
    gravados: list[str] = []
    for posicao, modelo in enumerate(MODELOS):
        try:
            return _turno(
                modelo,
                gravados,
                cliente,
                agente,
                nome_agente,
                analises,
                escritor,
                memoria,
                historico,
                pergunta,
                auto,
                perguntar,
            )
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
    parser.add_argument(
        "--auto-confirm", action="store_true", help="grava sem perguntar (só para testes)"
    )
    opcoes = parser.parse_args()

    migrar(opcoes.banco)
    cliente = genai.Client()
    analises, escritor = Analises(opcoes.banco), Escritor(opcoes.banco)
    memoria = criar_memoria(opcoes.banco, cliente)
    historico: list[Any] = []
    print(f"Agente {opcoes.agente} (com RAG de médio prazo). Linha vazia para sair.")
    while pergunta := input("\nVocê: ").strip():
        try:
            escritor.hoje = date.today()
            print(
                "\nInception:",
                responder(
                    cliente,
                    AGENTES[opcoes.agente],
                    opcoes.agente,
                    analises,
                    escritor,
                    memoria,
                    historico,
                    pergunta,
                    opcoes.auto_confirm,
                ),
            )
        except (errors.APIError, RuntimeError) as erro:
            print(f"Erro na API: {erro}\nSe apareceu '✔ Gravado', não repita o registro.")


if __name__ == "__main__":
    main()