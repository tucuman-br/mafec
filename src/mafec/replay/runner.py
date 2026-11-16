"""Replay: compila e executa um programa com as entradas de um contraexemplo.

O driver é gerado de forma determinística (sem LLM). Os programas rodam com UBSan
(-fsanitize=undefined) em cada compilador disponível da lista `compilers`, com limites de
CPU, memória e tamanho de arquivo. UB é considerado observado se QUALQUER compilador o
acusar (união): um "runtime error" do UBSan é UB real, então a união só aumenta a cobertura.
Se nenhum acusar UB mas os valores de retorno discordarem entre compiladores, o resultado
é marcado como discordância (e o C2 o trata como inconclusivo).

LIMITAÇÃO (decisions.md, D8): isto limita recursos, mas NÃO é um sandbox de segurança
completo. Isolamento real (bubblewrap, namespaces ou contêiner) fica para a Etapa 4,
antes de analisar código não confiável.
"""
from __future__ import annotations

import re
import resource
import shutil
import subprocess
from pathlib import Path

from mafec.config import Config
from mafec.encoder.miter import MiterError, _check_spec, _inline, _norm
from mafec.types import FuncSpec, ProgramRun

_RESULT = re.compile(r"MAFEC_RESULT (-?\d+)")


def _is_unsigned(t: str) -> bool:
    t = _norm(t)
    return t.startswith("unsigned") or t.startswith("uint")


def _literal(v: int, t: str) -> str:
    t = _norm(t)
    if _is_unsigned(t):
        return f"({t})({v % 2**64}ULL)"
    lit = "(-9223372036854775807LL-1)" if v == -2**63 else f"{v}LL"
    return f"({t})({lit})"


def build_driver(src: str, spec: FuncSpec, tag: str, values: dict[str, int],
                 label: str) -> str:
    """Driver nativo: chama a função do programa `tag` ('A' ou 'B') e imprime o retorno."""
    _check_spec(spec)
    lines = ["int main(void) {"]
    for p in spec.params:
        if p.name not in values:
            raise MiterError(f"contraexemplo sem valor para o parâmetro {p.name!r}")
        lines.append(f"  {_norm(p.type)} in_{p.name} = {_literal(values[p.name], p.type)};")
    args = ", ".join(f"in_{p.name}" for p in spec.params)
    lines.append(f"  {_norm(spec.ret)} r = {spec.name}_{tag}({args});")
    if _is_unsigned(spec.ret):
        lines.append('  printf("MAFEC_RESULT %llu\\n", (unsigned long long)r);')
    else:
        lines.append('  printf("MAFEC_RESULT %lld\\n", (long long)r);')
    lines += ["  return 0;", "}"]
    return ("#include <stdio.h>\n#include <stdint.h>\n"
            + _inline(src, label, spec.name, tag) + "\n".join(lines) + "\n")


def _limits(cpu_s: int, mem_mb: int):
    def apply() -> None:
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_s, cpu_s))
        resource.setrlimit(resource.RLIMIT_AS, (mem_mb << 20, mem_mb << 20))
        resource.setrlimit(resource.RLIMIT_FSIZE, (1 << 20, 1 << 20))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    return apply


def _run_one(cfg: Config, cc: str, c_text: str, stem: str, workdir: Path,
             label: str) -> ProgramRun:
    src, exe = workdir / f"{stem}.c", workdir / f"{stem}.bin"
    src.write_text(c_text, encoding="utf-8")
    cmd = [cc, "-O0", "-std=gnu17", "-w", "-fsanitize=undefined",
           "-fno-sanitize-recover=undefined", str(src), "-o", str(exe)]
    cp = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if cp.returncode != 0:
        return ProgramRun(label, False, cp.returncode, None, False,
                          stderr=cp.stderr[-400:], error="falha de compilação")
    try:
        rp = subprocess.run([str(exe)], capture_output=True, text=True,
                            timeout=cfg.replay_timeout_s + 2, cwd=str(workdir),
                            env={"PATH": "/usr/bin:/bin", "UBSAN_OPTIONS": "print_stacktrace=0"},
                            preexec_fn=_limits(cfg.replay_timeout_s, cfg.replay_memory_mb))
    except subprocess.TimeoutExpired:
        return ProgramRun(label, True, -1, None, False, timed_out=True, error="timeout")
    m = _RESULT.search(rp.stdout)
    return ProgramRun(label, True, rp.returncode, int(m.group(1)) if m else None,
                      "runtime error" in rp.stderr, False, rp.stderr[-400:])


def compile_and_run(cfg: Config, c_text: str, name: str, workdir: Path,
                    label: str | None = None) -> ProgramRun:
    """Executa o programa em cada compilador disponível e agrega (união de UB)."""
    label = label or name
    workdir.mkdir(parents=True, exist_ok=True)
    runs: list[tuple[str, ProgramRun]] = []
    for cc in cfg.compilers:
        if shutil.which(cc):
            runs.append((cc, _run_one(cfg, cc, c_text, f"{name}_{cc}", workdir, label)))
    if not runs:
        return ProgramRun(label, False, -1, None, False,
                          error=f"nenhum compilador disponível entre {cfg.compilers}")
    ok = [(cc, r) for cc, r in runs if r.compiled]
    if not ok:
        cc, r = runs[0]
        return ProgramRun(label, False, r.returncode, None, False, stderr=r.stderr,
                          error=f"falha de compilação ({cc})")
    per = {cc: ("UB" if r.ub_detected else "timeout" if r.timed_out else f"ret {r.value}")
           for cc, r in ok}
    ub = any(r.ub_detected for _, r in ok)
    timed = any(r.timed_out for _, r in ok)
    values = {r.value for _, r in ok if r.value is not None and not r.ub_detected}
    error, value = "", None
    if not ub and not timed:
        if len(values) == 1:
            value = next(iter(values))
        elif len(values) > 1:
            error = f"compiladores discordam sem UB detectado: {per}"
    first = next((r for _, r in ok if r.ub_detected), ok[0][1])
    return ProgramRun(label, True, first.returncode, value, ub, timed, first.stderr,
                      error, per)


def selfcheck(cfg: Config) -> tuple[bool, str]:
    """Pré-checagem: há compilador com UBSan funcionando? Avisa se o clang estiver ausente."""
    trivial = '#include <stdio.h>\nint main(void){puts("MAFEC_RESULT 0");return 0;}\n'
    work = Path(cfg.work_dir) / "replay_selfcheck"
    work.mkdir(parents=True, exist_ok=True)
    good, bad = [], []
    for cc in cfg.compilers:
        if not shutil.which(cc):
            bad.append(f"{cc} ausente")
            continue
        r = _run_one(cfg, cc, trivial, f"selfcheck_{cc}", work, cc)
        (good if r.compiled and r.returncode == 0 and r.value == 0 else bad).append(
            cc if r.compiled and r.returncode == 0 and r.value == 0 else f"{cc}: {r.error or r.stderr[-80:]}")
    if not good:
        return False, "nenhum compilador com UBSan funcional: " + "; ".join(bad)
    msg = "compiladores OK: " + ", ".join(good)
    if "clang" not in good:
        msg += " | AVISO: sem clang, a detecção de UB pode falhar (ver D9)"
    if bad:
        msg += " | " + "; ".join(bad)
    return True, msg
