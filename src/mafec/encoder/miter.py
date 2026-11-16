"""Gerador determinístico do miter em C para o ESBMC.

Nenhuma LLM participa daqui: o harness é produzido por código simples e auditável.
Os dois programas são incorporados ao arquivo, com a função comparada renomeada
(f -> f_A e f -> f_B) por macro.
"""
from __future__ import annotations

import re
from pathlib import Path

from mafec.types import FuncSpec

EQUIV_MSG = "MAFEC_EQUIV"
REACH_MSG = "MAFEC_REACH"
IN_PREFIX = "mafec_in_"


class MiterError(ValueError):
    pass


# tipo C -> sufixo da função __VERIFIER_nondet_*
_NONDET = {
    "char": "char", "signed char": "char", "int8_t": "char",
    "unsigned char": "uchar", "uint8_t": "uchar",
    "short": "short", "int16_t": "short",
    "unsigned short": "ushort", "uint16_t": "ushort",
    "int": "int", "int32_t": "int",
    "unsigned": "uint", "unsigned int": "uint", "uint32_t": "uint",
    "long": "long", "long long": "long", "int64_t": "long",
    "unsigned long": "ulong", "unsigned long long": "ulong", "uint64_t": "ulong",
}
_SUFFIX_TYPE = {
    "char": "char", "uchar": "unsigned char", "short": "short",
    "ushort": "unsigned short", "int": "int", "uint": "unsigned int",
    "long": "long", "ulong": "unsigned long",
}
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _norm(t: str) -> str:
    return " ".join(t.split())


def _nondet(t: str) -> str:
    key = _norm(t)
    if key not in _NONDET:
        raise MiterError(f"tipo não suportado nesta etapa: {t!r}")
    return f"({key})__VERIFIER_nondet_{_NONDET[key]}()"


def _check_spec(spec: FuncSpec) -> None:
    if not _IDENT.match(spec.name):
        raise MiterError(f"nome de função inválido: {spec.name!r}")
    _nondet(spec.ret)
    for p in spec.params:
        if not _IDENT.match(p.name):
            raise MiterError(f"nome de parâmetro inválido: {p.name!r}")
        _nondet(p.type)


def _prelude() -> str:
    lines = ["#include <stdint.h>",
             "extern void __ESBMC_assume(_Bool);",
             "extern void __ESBMC_assert(_Bool, const char *);"]
    for suf, ctype in _SUFFIX_TYPE.items():
        lines.append(f"extern {ctype} __VERIFIER_nondet_{suf}(void);")
    return "\n".join(lines) + "\n"


def _inline(src: str, label: str, fn: str, tag: str) -> str:
    return (f"#define {fn} {fn}_{tag}\n"
            f"#line 1 \"{label}\"\n"
            f"{src.rstrip()}\n"
            f"#undef {fn}\n")


def _domain_expr(expr: str, spec: FuncSpec) -> str:
    names = "|".join(re.escape(p.name) for p in spec.params)
    if not names:
        return expr
    return re.sub(rf"\b({names})\b", lambda m: IN_PREFIX + m.group(1), expr)


def _main(spec: FuncSpec, mode: str) -> str:
    out = ["int main(void) {"]
    for p in spec.params:
        out.append(f"  {_norm(p.type)} {IN_PREFIX}{p.name} = {_nondet(p.type)};")
    for d in spec.domain:
        out.append(f"  __ESBMC_assume({_domain_expr(d, spec)});")
    args = ", ".join(IN_PREFIX + p.name for p in spec.params)
    ret = _norm(spec.ret)
    if mode == "equiv":
        out.append(f"  {ret} mafec_ra = {spec.name}_A({args});")
        out.append(f"  {ret} mafec_rb = {spec.name}_B({args});")
        out.append(f'  __ESBMC_assert(mafec_ra == mafec_rb, "{EQUIV_MSG}");')
    elif mode == "ub_a":
        out.append(f"  {ret} mafec_ra = {spec.name}_A({args});")
        out.append("  (void)mafec_ra;")
    elif mode == "ub_b":
        out.append(f"  {ret} mafec_rb = {spec.name}_B({args});")
        out.append("  (void)mafec_rb;")
    elif mode == "reach":
        # teste de vacuidade (V1): o domínio D (com as premissas) é satisfatível?
        out.append(f'  __ESBMC_assert(0, "{REACH_MSG}");')
    else:
        raise MiterError(f"modo desconhecido: {mode!r}")
    out.append("  return 0;")
    out.append("}")
    return "\n".join(out) + "\n"


def build_miter(src_a: str, src_b: str, spec: FuncSpec, mode: str,
                label_a: str = "a.c", label_b: str = "b.c") -> str:
    """mode: 'equiv' (A contra B), 'ub_a' (só A), 'ub_b' (só B) ou 'reach' (só o domínio)."""
    _check_spec(spec)
    parts = [_prelude()]
    if mode in ("equiv", "ub_a"):
        parts.append(_inline(src_a, label_a, spec.name, "A"))
    if mode in ("equiv", "ub_b"):
        parts.append(_inline(src_b, label_b, spec.name, "B"))
    parts.append(_main(spec, mode))
    return "\n".join(parts)


def write_miter(path: Path, *args, **kwargs) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(build_miter(*args, **kwargs), encoding="utf-8")
    return path
