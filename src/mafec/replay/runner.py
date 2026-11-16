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
from mafec.replay import sandbox
from mafec.types import FuncSpec, ProgramRun

_RESULT = re.compile(r"MAFEC_RESULT (-?\d+)")

# perfis de sanitizer (C4): nome -> (flags de compilação, opções de ambiente, usa limite de memória?)
PROFILES = {
    "ubsan": (["-fsanitize=undefined", "-fno-sanitize-recover=undefined"],
              {"UBSAN_OPTIONS": "print_stacktrace=0"}, True),
    # ASan reserva muito espaço virtual: RLIMIT_AS não se aplica; o limite fica no tempo de CPU
    "asan": (["-fsanitize=address,undefined", "-fno-sanitize-recover=all"],
             {"UBSAN_OPTIONS": "print_stacktrace=0", "ASAN_OPTIONS": "detect_leaks=0:abort_on_error=0"}, False),
}

_UB_KINDS = [
    ("signed-overflow", re.compile(r"signed integer overflow")),
    ("div-zero", re.compile(r"division by zero")),
    ("shift", re.compile(r"shift exponent|shift of|left shift")),
    ("out-of-bounds", re.compile(r"index \d+ out of bounds|buffer-overflow|out of bounds")),
    ("null-deref", re.compile(r"null pointer|SEGV on unknown address 0x0000")),
    ("use-after-free", re.compile(r"use-after-free|use-after-scope|use-after-return")),
    ("invalid-conversion", re.compile(r"outside the range of representable|implicit conversion")),
]


def classify_ub(stderr: str) -> list[str]:
    """C4: classe(s) de UB que o sanitizer relatou (para a trilha de auditoria)."""
    return [k for k, rx in _UB_KINDS if rx.search(stderr)] or (["other"] if _is_ub(stderr) else [])


_RESOURCE = ("rss limit", "allocation-size-too-big", "out of memory", "requested allocation size")


def _is_ub(stderr: str) -> bool:
    """UB relatado pelo UBSan/ASan. Esgotar recurso (RSS, alocação gigante) NÃO é UB do programa."""
    if any(m in stderr for m in _RESOURCE):
        return "runtime error" in stderr
    return "runtime error" in stderr or "AddressSanitizer" in stderr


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


def _limits(cpu_s: int, mem_mb: int | None):
    def apply() -> None:
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_s, cpu_s))
        if mem_mb:
            resource.setrlimit(resource.RLIMIT_AS, (mem_mb << 20, mem_mb << 20))
        resource.setrlimit(resource.RLIMIT_FSIZE, (1 << 20, 1 << 20))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    return apply


def _run_one(cfg: Config, cc: str, c_text: str, stem: str, workdir: Path,
             label: str, profile: str = "ubsan") -> ProgramRun:
    flags, env, limit_mem = PROFILES[profile]
    env = {k: (v + f":hard_rss_limit_mb={cfg.replay_memory_mb}:max_allocation_size_mb={cfg.replay_memory_mb // 2}"
               if k == "ASAN_OPTIONS" else v) for k, v in env.items()}
    src, exe = workdir / f"{stem}.c", workdir / f"{stem}.bin"
    src.write_text(c_text, encoding="utf-8")
    cmd = [cc, "-O0", "-std=gnu17", "-w", *flags, str(src), "-o", str(exe)]
    try:
        cp = subprocess.run(sandbox.wrap(cfg, cmd, workdir), capture_output=True, text=True, timeout=60,
                            env={"PATH": "/usr/bin:/bin"})
    except subprocess.TimeoutExpired:
        return ProgramRun(label, False, -1, None, False, timed_out=True, error="timeout de compilação")
    if cp.returncode != 0:
        return ProgramRun(label, False, cp.returncode, None, False,
                          stderr=cp.stderr[-400:], error="falha de compilação")
    try:
        rp = subprocess.run(sandbox.wrap(cfg, [str(exe)], workdir, env=env), capture_output=True, text=True,
                            timeout=cfg.replay_timeout_s + 2, cwd=str(workdir),
                            env={"PATH": "/usr/bin:/bin", **env},
                            preexec_fn=_limits(cfg.replay_timeout_s, cfg.replay_memory_mb if limit_mem else None))
    except subprocess.TimeoutExpired:
        return ProgramRun(label, True, -1, None, False, timed_out=True, error="timeout")
    m = _RESULT.search(rp.stdout)
    if m is None and rp.returncode in (-9, -24, 137, 152):     # SIGKILL/SIGXCPU: estourou o limite de CPU
        return ProgramRun(label, True, rp.returncode, None, False, timed_out=True, error="limite de CPU")
    kinds = classify_ub(rp.stderr)
    return ProgramRun(label, True, rp.returncode, int(m.group(1)) if m else None,
                      _is_ub(rp.stderr), False, rp.stderr[-400:], ub_kinds=kinds)


def compile_and_run(cfg: Config, c_text: str, name: str, workdir: Path,
                    label: str | None = None) -> ProgramRun:
    """Executa o programa em cada (compilador, perfil) disponível e agrega (união de UB).

    O perfil ubsan é obrigatório. Perfis extras (asan) que não compilam/linkam no ambiente são
    descartados (e anotados); nunca contam como falha do programa.
    """
    label = label or name
    workdir.mkdir(parents=True, exist_ok=True)
    runs: list[tuple[str, ProgramRun]] = []
    notes: dict[str, str] = {}
    for cc in cfg.compilers:
        if not shutil.which(cc):
            continue
        for prof in dict.fromkeys(["ubsan", *cfg.profiles]):
            key = cc if prof == "ubsan" else f"{cc}+{prof}"
            r = _run_one(cfg, cc, c_text, f"{name}_{cc}_{prof}", workdir, label, prof)
            if prof != "ubsan" and not r.compiled:
                notes[key] = "indisp"
                continue
            runs.append((key, r))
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
    per.update(notes)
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
    kinds = sorted({k for _, r in ok for k in r.ub_kinds})
    return ProgramRun(label, True, first.returncode, value, ub, timed, first.stderr,
                      error, per, kinds)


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
    for prof in (x for x in cfg.profiles if x != "ubsan"):
        okp = [cc for cc in cfg.compilers if shutil.which(cc)
               and (lambda r: r.compiled and r.returncode == 0 and r.value == 0)(
                   _run_one(cfg, cc, trivial, f"selfcheck_{cc}_{prof}", work, cc, prof))]
        msg += f" | perfil {prof}: " + (", ".join(okp) if okp else "INDISPONÍVEL (será descartado)")
    if bad:
        msg += " | " + "; ".join(bad)
    return True, msg
