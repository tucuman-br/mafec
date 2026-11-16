"""Tipos centrais do MAFEC (Etapa 1)."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class Status(str, Enum):
    SAT = "sat"          # ESBMC: VERIFICATION FAILED (propriedade violada)
    UNSAT = "unsat"      # ESBMC: VERIFICATION SUCCESSFUL
    UNKNOWN = "unknown"  # timeout, limite de desenrolamento insuficiente etc.
    ERROR = "error"      # falha de execução ou de conversão


class Verdict(str, Enum):
    EQUIVALENT = "equivalent"
    NOT_EQUIVALENT = "not_equivalent"
    NOT_PROVEN = "not_proven"


@dataclass(frozen=True)
class Param:
    name: str
    type: str


@dataclass(frozen=True)
class FuncSpec:
    """Contrato da função comparada. O domínio D vem do usuário (guarda T4)."""
    name: str
    ret: str
    params: tuple[Param, ...]
    domain: tuple[str, ...] = ()


@dataclass
class EsbmcRun:
    query: str
    status: Status
    cmd: list[str]
    returncode: int
    elapsed_s: float
    violated_property: str | None = None
    bound_insufficient: bool = False
    counterexample: dict[str, int] = field(default_factory=dict)
    log_path: str = ""
    error: str = ""


@dataclass
class CheckResult:
    verdict: Verdict
    reason: str
    unwind: int
    domain: list[str]
    counterexample: dict[str, int] = field(default_factory=dict)
    runs: list[EsbmcRun] = field(default_factory=list)
