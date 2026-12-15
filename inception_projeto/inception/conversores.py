"""Conversão e validação de valores, datas e textos."""
from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

_FORMATOS_DATA = (
    (r"\d{4}-\d{2}-\d{2}", "%Y-%m-%d"),
    (r"\d{2}/\d{2}/\d{4}", "%d/%m/%Y"),
    (r"\d{2}-\d{2}-\d{4}", "%d-%m-%Y"),
    (r"\d{2}/\d{2}/\d{2}", "%d/%m/%y"),
    (r"\d{8}", "%Y%m%d"),
)


class ErroValidacao(ValueError):
    """Dado de entrada inválido ou inconsistente."""


def normalizar_texto(texto: str) -> str:
    """Versão sem acentos e em minúsculas, usada apenas para comparação."""
    decomposto = unicodedata.normalize("NFKD", texto)
    sem_acento = "".join(c for c in decomposto if not unicodedata.combining(c))
    return " ".join(sem_acento.casefold().split())


def converter_data(bruto: object, campo: str = "data") -> date:
    """Aceita date, datetime, ISO, formatos brasileiros e data OFX."""
    if isinstance(bruto, datetime):
        return bruto.date()
    if isinstance(bruto, date):
        return bruto
    if isinstance(bruto, str):
        texto = bruto.strip()
        # Descarta o horário: ISO ("T10:00") e OFX ("20261201120000[-3:BRT]").
        if match := re.match(r"(\d{4}-\d{2}-\d{2})[T ]\d{2}:", texto):
            texto = match[1]
        elif match := re.match(r"(\d{8})\d{6}(?:\.\d+)?(?:\[.*\])?$", texto):
            texto = match[1]
        for padrao, formato in _FORMATOS_DATA:
            if re.fullmatch(padrao, texto):
                try:
                    return datetime.strptime(texto, formato).date()
                except ValueError:
                    break  # ex.: 31/02
    raise ErroValidacao(f"{campo} inválida: {bruto!r}")


def converter_valor(bruto: object, separador_decimal: str = ",") -> Decimal:
    """Converte para Decimal preservando o sinal.

    O separador decimal é declarado pela fonte, nunca adivinhado: assim
    "1.234" não vira um valor mil vezes menor por engano.
    """
    if isinstance(bruto, bool) or bruto is None:
        raise ErroValidacao(f"valor inválido: {bruto!r}")
    if isinstance(bruto, str):
        texto = re.sub(r"\s|R\$", "", bruto)
        milhar = "." if separador_decimal == "," else ","
        m, d = re.escape(milhar), re.escape(separador_decimal)
        if not re.fullmatch(rf"[+-]?(\d{{1,3}}({m}\d{{3}})+|\d+)({d}\d{{1,2}})?", texto):
            raise ErroValidacao(f"valor em formato inesperado: {bruto!r}")
        texto = texto.replace(milhar, "").replace(separador_decimal, ".")
    elif isinstance(bruto, (int, float, Decimal)):
        texto = str(bruto)
    else:
        raise ErroValidacao(f"tipo de valor não suportado: {type(bruto).__name__}")
    try:
        valor = Decimal(texto)
        if not valor.is_finite() or valor == 0:
            raise ErroValidacao(f"valor deve ser finito e diferente de zero: {bruto!r}")
        centavos = valor.quantize(Decimal("0.01"))
    except InvalidOperation as erro:
        raise ErroValidacao(f"valor inválido: {bruto!r}") from erro
    if abs(centavos) >= Decimal("10000000000"):
        raise ErroValidacao(f"valor acima do limite: {bruto!r}")
    if centavos != valor:
        raise ErroValidacao(f"valor com mais de 2 casas decimais: {bruto!r}")
    return centavos
