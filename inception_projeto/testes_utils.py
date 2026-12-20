"""Apoio aos testes: Gemini simulado (sem internet, sem chave)."""
from __future__ import annotations

from types import SimpleNamespace as N
from typing import Any


def resposta(texto: str | None = None,
             chamadas: list[tuple[str, dict[str, Any]]] | None = None) -> Any:
    """Uma resposta do modelo: texto final ou pedidos de ferramenta."""
    from google.genai import types
    if chamadas:
        partes = [types.Part(function_call=types.FunctionCall(id=str(i), name=n, args=a))
                  for i, (n, a) in enumerate(chamadas)]
    else:
        partes = [types.Part(text=texto or "")]
    objetos = [p.function_call for p in partes if p.function_call]
    return N(candidates=[N(content=types.Content(role="model", parts=partes))],
             function_calls=objetos or None, text=texto)


class Gemini:
    """Cliente falso: devolve as respostas na ordem e guarda o que recebeu."""

    def __init__(self, *respostas: Any) -> None:
        self.fila = list(respostas)
        self.chamadas: list[dict[str, Any]] = []
        self.models = N(generate_content=self._gerar)

    def _gerar(self, **kwargs: Any) -> Any:
        self.chamadas.append(kwargs)
        return self.fila.pop(0)

    def ferramentas(self, indice: int = 0) -> set[str]:
        tools = self.chamadas[indice]["config"].tools
        return {f.name for t in tools for f in t.function_declarations}

    def instrucao(self, indice: int = 0) -> str:
        return str(self.chamadas[indice]["config"].system_instruction)

    def resultados_de_ferramenta(self, indice: int = -1) -> list[Any]:
        """Respostas de ferramenta que o modelo recebeu na chamada `indice`."""
        saida = []
        for conteudo in self.chamadas[indice]["contents"]:
            for parte in conteudo.parts:
                if getattr(parte, "function_response", None):
                    saida.append(parte.function_response.response["resultado"])
        return saida
