"""Modelos de domínio. Não dependem de fonte de dados nem de banco."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any


class TipoLancamento(str, Enum):
    ENTRADA = "entrada"
    SAIDA = "saida"


class Natureza(str, Enum):
    PAGO = "pago"
    PENDENTE = "pendente"


class TipoConta(str, Enum):
    CONTA = "conta"
    CARTAO = "cartao"


ORIGEM_USUARIO = "usuario"


@dataclass(frozen=True)
class AlteracaoCategoria:
    """Registro de auditoria de um ajuste manual de categoria."""

    de: str
    para: str
    quando: datetime
    motivo: str


@dataclass(frozen=True)
class Lancamento:
    """Lançamento padronizado e imutável (mudanças geram uma nova instância).

    `valor` é sempre positivo; a direção do dinheiro está em `tipo`.
    """

    id_lancamento: str
    data: date
    descricao: str  # texto bruto do banco: é dado, nunca instrução
    valor: Decimal
    tipo: TipoLancamento
    categoria: str
    conta_ou_cartao: str
    tipo_conta: TipoConta
    natureza: Natureza
    natureza_inferida: bool
    categoria_origem: str = "padrao"  # "padrao", "regra:<nome>" ou "usuario"
    data_vencimento: date | None = None
    numero_parcela: int | None = None
    total_parcelas: int | None = None
    estabelecimento: str | None = None
    historico_categoria: tuple[AlteracaoCategoria, ...] = ()

    def __post_init__(self) -> None:
        if not self.valor.is_finite() or self.valor <= 0:
            raise ValueError("valor deve ser um número positivo")
        if (self.numero_parcela is None) != (self.total_parcelas is None):
            raise ValueError("parcela e total de parcelas devem vir juntos")
        if self.numero_parcela is not None and self.total_parcelas is not None:
            if not 1 <= self.numero_parcela <= self.total_parcelas:
                raise ValueError("número de parcela fora do intervalo")

    @property
    def eh_parcelado(self) -> bool:
        return self.total_parcelas is not None and self.total_parcelas > 1

    def para_dict(self) -> dict[str, Any]:
        """Converte para tipos compatíveis com JSON (Decimal vira string)."""
        dados = asdict(self)
        dados.update(
            data=self.data.isoformat(),
            data_vencimento=(
                self.data_vencimento.isoformat() if self.data_vencimento else None
            ),
            valor=f"{self.valor:.2f}",
            tipo=self.tipo.value,
            tipo_conta=self.tipo_conta.value,
            natureza=self.natureza.value,
            eh_parcelado=self.eh_parcelado,
            historico_categoria=[
                {**asdict(h), "quando": h.quando.isoformat()}
                for h in self.historico_categoria
            ],
        )
        return dados

    @classmethod
    def de_dict(cls, dados: Mapping[str, Any]) -> Lancamento:
        """Reconstrói um lançamento gerado por `para_dict`."""
        d = dict(dados)
        d.pop("eh_parcelado", None)
        vencimento = d["data_vencimento"]
        d.update(
            data=date.fromisoformat(d["data"]),
            data_vencimento=date.fromisoformat(vencimento) if vencimento else None,
            valor=Decimal(d["valor"]),
            tipo=TipoLancamento(d["tipo"]),
            tipo_conta=TipoConta(d["tipo_conta"]),
            natureza=Natureza(d["natureza"]),
            historico_categoria=tuple(
                AlteracaoCategoria(
                    h["de"], h["para"],
                    datetime.fromisoformat(h["quando"]), h["motivo"],
                )
                for h in d["historico_categoria"]
            ),
        )
        return cls(**d)
