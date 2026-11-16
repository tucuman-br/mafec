"""Verdade-terreno por enumeração exaustiva (independente do ESBMC).

Para cada entrada do domínio D, executa A e B nativamente e compara, segundo a Eq. (1):
  - U_A(x) = U_B(x)?   UB é observado por UBSan em modo trap (-fsanitize-undefined-trap-on-error)
                       e capturado por sigsetjmp/siglongjmp, sem fork (rápido);
  - se não há UB, A(x) = B(x)?

O rótulo "equivalent" só é emitido quando TODO o domínio foi enumerado. Limitação documentada:
a verdade é relativa às classes de UB que o UBSan detecta (overflow com sinal, shift, divisão por
zero, acesso inválido etc.); UB que o UBSan não vê não entra no rótulo.
"""
from __future__ import annotations

import json
import re
import resource
import shutil
import subprocess
import time
from pathlib import Path

from mafec.config import Config
from mafec.encoder.miter import MiterError, _check_spec, _inline, _norm
from mafec.pairs import Pair
from mafec.replay import sandbox
from mafec.replay.runner import _is_unsigned

_DEFAULT_RANGES = {
    "char": (-128, 127), "signed char": (-128, 127), "int8_t": (-128, 127),
    "unsigned char": (0, 255), "uint8_t": (0, 255),
    "short": (-32768, 32767), "int16_t": (-32768, 32767),
    "unsigned short": (0, 65535), "uint16_t": (0, 65535),
}
_FULL = {**_DEFAULT_RANGES,
         "int": (-2**31, 2**31 - 1), "int32_t": (-2**31, 2**31 - 1),
         "unsigned": (0, 2**32 - 1), "unsigned int": (0, 2**32 - 1), "uint32_t": (0, 2**32 - 1)}


class TruthError(RuntimeError):
    pass


def _ranges(pair: Pair) -> dict[str, list[tuple[int, int]]]:
    out = {}
    for p in pair.spec.params:
        if p.name in pair.enum_ranges:
            out[p.name] = pair.enum_ranges[p.name]
        elif _norm(p.type) in _DEFAULT_RANGES:
            out[p.name] = [_DEFAULT_RANGES[_norm(p.type)]]
        else:
            raise TruthError(f"informe enum_ranges para {p.name!r} (tipo {p.type!r} tem 32 bits ou mais)")
        for lo, hi in out[p.name]:
            if lo > hi:
                raise TruthError(f"faixa inválida para {p.name!r}: {lo}..{hi}")
    return out


def scan_size(pair: Pair) -> int:
    n = 1
    for ivs in _ranges(pair).values():
        n *= sum(hi - lo + 1 for lo, hi in ivs)
    return n


def _single_interval_params(pair: Pair) -> bool:
    return all(len(v) == 1 for v in _ranges(pair).values())


def _fmt(t: str) -> str:
    return "%llu" if _is_unsigned(t) else "%lld"


def _cast(t: str) -> str:
    return "(unsigned long long)" if _is_unsigned(t) else "(long long)"


def build_enum_driver(pair: Pair) -> str:
    spec = pair.spec
    _check_spec(spec)
    rng = _ranges(pair)
    ret = _norm(spec.ret)
    params = ", ".join(f"{_norm(p.type)} {p.name}" for p in spec.params)
    args = ", ".join(p.name for p in spec.params)
    src_a = pair.a_path.read_text(encoding="utf-8")
    src_b = pair.b_path.read_text(encoding="utf-8")
    out = ["#include <stdio.h>", "#include <stdint.h>", "#include <string.h>",
           "#include <signal.h>", "#include <setjmp.h>",
           _inline(src_a, pair.a_path.name, spec.name, "A"),
           _inline(src_b, pair.b_path.name, spec.name, "B"),
           "static sigjmp_buf mafec_jb;",
           "static void mafec_on_trap(int s) { (void)s; siglongjmp(mafec_jb, 1); }"]
    for tag in ("A", "B"):
        out.append(f"static int mafec_call_{tag}({params}, {ret} *mafec_out) {{\n"
                   f"  if (sigsetjmp(mafec_jb, 0)) return 1;\n"
                   f"  *mafec_out = {spec.name}_{tag}({args});\n  return 0;\n}}")
    out.append("int main(void) {\n  struct sigaction sa; memset(&sa, 0, sizeof sa);\n"
               "  sa.sa_handler = mafec_on_trap; sigemptyset(&sa.sa_mask); sa.sa_flags = SA_NODEFER;\n"
               "  sigaction(SIGILL, &sa, 0); sigaction(SIGTRAP, &sa, 0); sigaction(SIGFPE, &sa, 0);\n"
               "  unsigned long long edge = 0, scanned = 0, in_dom = 0, ub_a = 0, ub_b = 0, ub_both = 0, u_mis = 0, o_mis = 0;\n"
               "  int w_u = 0, w_o = 0;")
    ind = "  "
    for i, p in enumerate(spec.params):
        ivs = rng[p.name]
        flat = ", ".join(f"{{{lo}LL, {hi}LL}}" for lo, hi in ivs)
        out.append(f"{ind}static const long long R{i}[][2] = {{{flat}}};")
        out.append(f"{ind}for (int k{i} = 0; k{i} < {len(ivs)}; k{i}++)")
        out.append(f"{ind}for (long long i{i} = R{i}[k{i}][0]; i{i} <= R{i}[k{i}][1]; i{i}++) {{")
        ind += "  "
        out.append(f"{ind}{_norm(p.type)} {p.name} = ({_norm(p.type)})i{i};")
    out.append(f"{ind}scanned++;")
    dom = " && ".join(f"({d})" for d in spec.domain) or "1"
    out.append(f"{ind}if (!({dom})) continue;")
    out.append(f"{ind}in_dom++;")
    edge = " || ".join(f"i{i} == R{i}[0][0] || i{i} == R{i}[{len(rng[p.name]) - 1}][1]"
                       for i, p in enumerate(spec.params))
    out.append(f"{ind}if ({edge}) edge++;")
    out.append(f"{ind}{ret} ra = 0, rb = 0;")
    out.append(f"{ind}int ta = mafec_call_A({args}, &ra), tb = mafec_call_B({args}, &rb);")
    out.append(f"{ind}ub_a += ta; ub_b += tb; ub_both += (ta && tb);")
    inputs_fmt = " ".join(f"{p.name}={_fmt(p.type)}" for p in spec.params)
    inputs_args = ", ".join(f"{_cast(p.type)}{p.name}" for p in spec.params)
    rf, rc = _fmt(ret), _cast(ret)
    out.append(f"{ind}if (ta != tb) {{ u_mis++; if (w_u < 3) {{ w_u++; "
               f'printf("W ub {inputs_fmt} A=%s B=%s\\n", {inputs_args}, ta ? "UB" : "ok", tb ? "UB" : "ok"); }} }}')
    out.append(f"{ind}else if (!ta && ra != rb) {{ o_mis++; if (w_o < 3) {{ w_o++; "
               f'printf("W out {inputs_fmt} A={rf} B={rf}\\n", {inputs_args}, {rc}ra, {rc}rb); }} }}')
    for _ in spec.params:
        ind = ind[:-2]
        out.append(f"{ind}}}")
    out.append('  printf("S %llu %llu %llu %llu %llu %llu %llu %llu\\n", edge, scanned, in_dom, ub_a, ub_b, ub_both, u_mis, o_mis);\n'
               "  return 0;\n}")
    return "\n".join(out) + "\n"


def _limits(cpu_s: int):
    def apply() -> None:
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_s, cpu_s))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    return apply


def run_truth(pair: Pair, cfg: Config, persist: bool = True, covers_domain: bool = False,
              max_scan: int | None = None) -> dict:
    """Roda a enumeração e devolve o registro (gravado em benchmarks/ground_truth/ se persist).

covers_domain=True declara que as faixas cobrem exatamente D∩região (uso do auditor, Etapa 4a),
o que torna a enumeração exaustiva por construção. max_scan sobrepõe truth.max_scan.
"""
    size = scan_size(pair)
    limit = max_scan if max_scan is not None else cfg.truth_max_scan
    if size > limit:
        raise TruthError(f"varredura de {size} combinações excede o limite {limit}")
    cc = next((c for c in cfg.compilers if shutil.which(c)), None)
    if cc is None:
        raise TruthError(f"nenhum compilador disponível entre {cfg.compilers}")
    work = Path(cfg.work_dir) / pair.id / ("truth" if persist else "region")
    work.mkdir(parents=True, exist_ok=True)
    src, exe = work / "enum.c", work / "enum.bin"
    src.write_text(build_enum_driver(pair), encoding="utf-8")
    cp = subprocess.run(sandbox.wrap(cfg, [cc, "-O0", "-std=gnu17", "-w", "-fsanitize=undefined",
                                          "-fsanitize-undefined-trap-on-error", str(src), "-o", str(exe)], work),
                        capture_output=True, text=True, timeout=120, env={"PATH": "/usr/bin:/bin"})
    if cp.returncode != 0:
        raise TruthError(f"falha ao compilar o enumerador ({cc}): {cp.stderr[-400:]}")
    t0 = time.monotonic()
    try:
        rp = subprocess.run(sandbox.wrap(cfg, [str(exe)], work), capture_output=True, text=True,
                            timeout=cfg.truth_timeout_s + 30, cwd=str(work),
                            preexec_fn=_limits(cfg.truth_timeout_s))
    except subprocess.TimeoutExpired:
        raise TruthError("enumeração excedeu o tempo limite")
    if rp.returncode != 0:
        raise TruthError(f"enumerador terminou com código {rp.returncode}: {rp.stderr[-200:]}")
    summ = next((l for l in rp.stdout.splitlines() if l.startswith("S ")), None)
    if summ is None:
        raise TruthError("saída do enumerador sem resumo")
    edge, scanned, in_dom, ub_a, ub_b, ub_both, u_mis, o_mis = map(int, summ.split()[1:])
    wit = [l[2:] for l in rp.stdout.splitlines() if l.startswith("W ")]
    rng = _ranges(pair)
    full = all(len(ivs) == 1 and ivs[0] == _FULL.get(_norm(p.type))
               for p, ivs in ((p, rng[p.name]) for p in pair.spec.params))
    exhaustive = covers_domain or (_single_interval_params(pair) and (edge == 0 or full))
    diverges = bool(u_mis or o_mis)
    rec = {
        "id": pair.id,
        "source_hash": pair.source_hash(),
        "status": "exhaustive" if exhaustive else "sampled",
        "label": "not_equivalent" if diverges else ("equivalent" if exhaustive else "unknown"),
        "domain_touches_range_edge": edge > 0,
        "scanned": scanned, "in_domain": in_dom,
        "ub_a": ub_a, "ub_b": ub_b, "ub_both": ub_both,
        "ub_mismatch": u_mis, "output_mismatch": o_mis,
        "witnesses": wit,
        "compiler": cc,
        "ub_detection": "ubsan-trap" + ("" if cc == "clang" else " (gcc: pode perder UB, ver D9)"),
        "elapsed_s": round(time.monotonic() - t0, 2),
    }
    if in_dom == 0:
        raise TruthError("o domínio D está vazio")
    if persist:
        pair.truth_path.parent.mkdir(parents=True, exist_ok=True)
        pair.truth_path.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    return rec


def load_truth(pair: Pair) -> dict | None:
    return json.loads(pair.truth_path.read_text(encoding="utf-8")) if pair.truth_path.exists() else None


def check_label(pair: Pair) -> tuple[str, str]:
    """(estado, detalhe): ok | sem_verdade | desatualizada | diverge | sem_rotulo."""
    t = load_truth(pair)
    if pair.expected is None:
        return "sem_rotulo", "meta.json sem 'expected'"
    if t is None:
        return "sem_verdade", "rode `mafec truth-all`"
    if t.get("source_hash") != pair.source_hash():
        return "desatualizada", "fontes mudaram depois da enumeração"
    if t["label"] == "unknown":
        return "parcial", "enumeração amostrada/parcial sem divergência: não prova equivalência; " \
                          "alargue enum_ranges (intervalo único que cubra D) ou ajuste o rótulo"
    if t["label"] != pair.expected:
        return "diverge", f"expected={pair.expected} mas a enumeração deu {t['label']} " \
                          f"(ub={t['ub_mismatch']}, saída={t['output_mismatch']}; {t['witnesses'][:1]})"
    return "ok", f"{t['in_domain']} entradas, {t['compiler']}"
