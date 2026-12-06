"""Tipos centrais do MAFEC (Etapa 1)."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class Status(str, Enum):
    SAT = "sat"          # ESBMC: VERIFICATION FAILED (propriedade violada)
    UNSAT = "unsat"      # ESBMC: VERIFICATION SUCCESSFUL
    UNKNOWN = "unknown"  # timeout, limite de desenrolamento insuficiente etc.
    ERROR = "error"      # falha de execução ou de conversão


class Confidence(str, Enum):
    A = "A"  # provado / reproduzido por execução concreta com base confiável reduzida
    B = "B"  # evidência empírica
    C = "C"  # heurístico


class ReplayOutcome(str, Enum):
    CONFIRMED = "confirmed"
    NOT_REPRODUCED = "not_reproduced"
    INCONCLUSIVE = "inconclusive"


class Verdict(str, Enum):
    EQUIVALENT = "equivalent"
    NOT_EQUIVALENT = "not_equivalent"
    INCONCLUSIVE = "inconclusive"   # evidências contraditórias (ex.: um verificador SAT, outro UNSAT)
    NOT_PROVEN = "not_proven"       # sem conclusão: timeout, UNKNOWN, erro ou fora do escopo (C1)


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
class ProgramRun:
    """Execução concreta de um programa (replay)."""
    name: str                 # "A" ou "B"
    compiled: bool
    returncode: int
    value: int | None         # valor de retorno impresso pelo driver
    ub_detected: bool         # UBSan acusou "runtime error"
    timed_out: bool = False
    stderr: str = ""
    error: str = ""
    per_compiler: dict[str, str] = field(default_factory=dict)
    ub_kinds: list[str] = field(default_factory=list)   # classificação do UB observado (C4)


@dataclass
class ReplayResult:
    outcome: ReplayOutcome
    detail: str
    inputs: dict[str, int] = field(default_factory=dict)
    run_a: ProgramRun | None = None
    run_b: ProgramRun | None = None


@dataclass
class CheckResult:
    verdict: Verdict
    reason: str
    unwind: int
    domain: list[str]
    counterexample: dict[str, int] = field(default_factory=dict)
    runs: list[EsbmcRun] = field(default_factory=list)
    kind: str = ""            # "output_divergence" | "ub_asymmetry" | ""
    ub_program: str = ""      # "A" ou "B" quando kind == "ub_asymmetry"
    confidence: Confidence | None = None
    replay: ReplayResult | None = None
    checks: list[dict] = field(default_factory=list)   # trilha de auditoria (Etapa 4a)
