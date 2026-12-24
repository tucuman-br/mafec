"""Rodada em lote do miter de programa inteiro (EquiBench/DCE) com a política de vereditos do MAFEC.

Por par: (1) execução NATIVA do miter (clang), (2) ESBMC com Z3 e, opcionalmente, (3) ESBMC com Bitwuzla.
Vereditos (mesma política do auditor):
  equivalent A      ESBMC prova nos dois solvers, e a execução nativa concorda
  equivalent B      ESBMC prova em um solver só (o outro ausente ou sem resposta)
  not_equivalent A  ESBMC acha diferença E a execução nativa a reproduz
  inconclusive      evidências em conflito (SAT x UNSAT, ESBMC x nativo) ou miter que não compila
  not_proven        silêncio do verificador (timeout, erro da ferramenta)
Saídas: CSV por par e resumo (contagens, matriz contra o rótulo, lista de conflitos e de rótulos sem diferença observável).
Uso: python equibench_batch.py DCE_0000.parquet --rt csmith_rt/runtime --gen csmith_gen --workdir lote --csv lote.csv -j 4
"""
from __future__ import annotations

import argparse
import csv
import re
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import equibench_miter as M          # noqa: E402
import equibench_tokdiff as T        # noqa: E402
import equibench_div as D            # noqa: E402

BASE_FLAGS = "--no-bounds-check --no-pointer-check --no-div-by-zero-check"
MEM_MB = 0                                            # limite de memória (espaço de endereçamento) por ESBMC; 0 = sem limite
UB_FLAGS = "--overflow-check --ub-shift-check"        # consulta de UB do MAFEC (config.flags_ub): sem os --no-*, checagens padrão ligadas
CAMPOS = ["pair", "rotulo", "nativo", "esbmc_z3", "esbmc_bw", "tempo_s", "tokens_iguais", "veredito", "classe", "motivo"]
CAMPOS_UB = CAMPOS + ["ub_a_z3", "ub_a_bw", "ub_a_nat", "ub_b_z3", "ub_b_bw", "ub_b_nat", "ub_estado"]
CAMPOS_DIV = CAMPOS_UB + ["div_a", "div_b", "tempo_div_s", "chamadas_llm"]    # com --div: certificado de divergência


def veredito(nat: str, z3: str, bw: str | None) -> tuple[str, str, str]:
    """(veredito, classe, motivo). nat: igual|DIFERENTE|ERRO|timeout; z3/bw: SUCCESSFUL|FAILED|timeout|ERRO|None."""
    if nat == "ERRO":
        return "inconclusive", "", "o miter não compila (fora do escopo)"
    silenciosos = ("timeout", "ERRO", "UNWIND", None)
    if z3 in silenciosos and bw in silenciosos:
        if "UNWIND" in (z3, bw):
            return "not_proven", "", "limite de desenrolamento: só a asserção de desenrolamento falhou"
        return "not_proven", "", f"sem resposta do verificador (z3={z3}, bitwuzla={bw})"
    res = [r for r in (z3, bw) if r not in silenciosos]
    if "FAILED" in res and "SUCCESSFUL" in res:
        return "inconclusive", "", "z3 e bitwuzla discordam (SAT x UNSAT)"
    if "FAILED" in res:
        if nat == "DIFERENTE":
            return "not_equivalent", "A", "diferença do ESBMC reproduzida pela execução nativa"
        return "inconclusive", "", f"SAT do ESBMC não reproduzido pela execução nativa ({nat})"
    # só SUCCESSFUL
    if nat == "DIFERENTE":
        return "inconclusive", "", "ESBMC prova equivalência, mas a execução nativa diverge"
    if nat == "timeout":
        return "inconclusive", "", "execução nativa sem resposta; prova do ESBMC não confirmada"
    return ("equivalent", "A", "ESBMC prova nos dois solvers; nativo igual") if len(res) == 2 else \
           ("equivalent", "B", "ESBMC prova em um solver; nativo igual")


def estado_ub(z3: str | None, bw: str | None, nat: str) -> str:
    """Estado de UB de UM programa: consulta de UB do ESBMC (z3 e, se UNSAT, bitwuzla) x execução nativa com UBSan+ASan.
    nat: ub | limpo | timeout | erro.
      UB         ESBMC acha UB e o sanitizer reproduz
      limpo      ESBMC sem UB nos dois solvers e o sanitizer terminou sem reportar
      limpo_B    sem UB, mas sem confirmação completa (2º solver ou sanitizer sem resposta): classe máxima B
      conflito   ESBMC e sanitizer discordam (inclui UB nativo que o ESBMC não vê, e SAT do ESBMC não reproduzido)
      UB_nativo  só o sanitizer viu UB; o ESBMC não respondeu
      silencio   consulta sem resposta (timeout, erro, desenrolamento) e nada visto pelo sanitizer
    """
    if nat == "ub":
        if z3 == "FAILED":
            return "UB"
        return "conflito" if z3 == "SUCCESSFUL" else "UB_nativo"
    if z3 == "FAILED":
        return "conflito"
    if z3 == "SUCCESSFUL":
        if bw == "FAILED":
            return "conflito"
        return "limpo" if (nat == "limpo" and bw == "SUCCESSFUL") else "limpo_B"
    return "silencio"


def precisa_equiv(sa: str, sb: str) -> bool:
    """A fase de equivalência de saídas só entra quando os dois programas estão sem UB ou os dois têm UB."""
    sem = ("limpo", "limpo_B")
    return (sa in sem and sb in sem) or (sa == "UB" and sb == "UB")


def compor_div(sa: str, sb: str) -> tuple[str, str, str]:
    """(veredito, classe, motivo) quando ao menos um programa tem DIVERGÊNCIA PROVADA (estado `diverge`).
    Laço infinito é comportamento definido em C (não é UB); o observável de quem diverge é ⊥.
      os dois divergem                       inconclusive (V-DIV2; decisão revisável: ⊥ = ⊥ não prova equivalência)
      um diverge, o outro termina sem UB     not_equivalent A (V-DIV); B se o outro só tem `limpo_B`
      um diverge, o outro sem resposta       not_proven
      um diverge, o outro com UB             inconclusive"""
    st = f"A={sa}, B={sb}"
    if sa == "diverge" and sb == "diverge":
        return "inconclusive", "", f"V-DIV2: divergência provada nos dois programas (certificado init+step+gate) ({st})"
    quem, outro = ("A", sb) if sa == "diverge" else ("B", sa)
    if outro == "limpo":
        return "not_equivalent", "A", f"V-DIV: só o programa {quem} diverge (certificado); o outro termina sem UB ({st})"
    if outro == "limpo_B":
        return "not_equivalent", "B", f"V-DIV: só o programa {quem} diverge (certificado); o outro termina, sem confirmação completa de UB ({st})"
    if outro == "silencio":
        return "not_proven", "", f"{quem} diverge (certificado), mas a consulta do outro programa não respondeu ({st})"
    return "inconclusive", "", f"{quem} diverge (certificado) e o outro programa está em estado {outro} ({st})"


def compor_ub(sa: str, sb: str, eq: tuple[str, str, str] | None) -> tuple[str, str, str]:
    """(veredito, classe, motivo) final com a fase de UB. eq = resultado da fase de equivalência (None se não rodou)."""
    st = f"A={sa}, B={sb}"
    if "conflito" in (sa, sb):
        return "inconclusive", "", f"UB: ESBMC e sanitizer nativo discordam ({st})"
    if "UB_nativo" in (sa, sb):
        return "inconclusive", "", f"UB visto pelo sanitizer nativo; consulta do ESBMC sem resposta ({st})"
    if "diverge" in (sa, sb):
        return compor_div(sa, sb)
    if "silencio" in (sa, sb):
        return "not_proven", "", f"consulta de UB sem resposta do verificador ({st})"
    if sa == "UB" and sb == "UB":
        if eq is None:
            raise ValueError("UB nos dois exige a fase de equivalência")
        v, c, m = eq
        if v == "equivalent":
            return "equivalent", c, f"UB nos dois programas (ESBMC e sanitizer); observáveis iguais | {m}"
        if v == "not_proven":
            return "not_proven", "", f"UB nos dois programas; equivalência de saídas sem resposta | {m}"
        return "inconclusive", "", f"UB nos dois programas e a igualdade das saídas não foi provada | {m}"
    if "UB" in (sa, sb):
        quem, outro = ("A", sb) if sa == "UB" else ("B", sa)
        if outro == "limpo":
            return "not_equivalent", "A", f"assimetria de UB: só o programa {quem} tem UB (ESBMC e sanitizer concordam)"
        return "inconclusive", "", f"assimetria de UB sem confirmação completa do outro programa ({st})"
    if eq is None:
        raise ValueError("sem UB nos dois exige a fase de equivalência")
    v, c, m = eq
    if v == "equivalent" and c == "A" and "limpo_B" in (sa, sb):
        c, m = "B", m + f" | UB sem confirmação completa ({st})"
    return v, c, m


def san_nativo(src: str, inc: list[str], timeout: int, opt: str = "-O0") -> str:
    """Executa UM programa com UBSan+ASan (aborta no 1º erro). ub | limpo | timeout | erro."""
    import os
    import tempfile
    d = Path(tempfile.mkdtemp(prefix="eqbub_"))
    try:
        (d / "p.c").write_text(src, encoding="utf-8")
        cp = subprocess.run(["clang", "-w", opt, "-fsanitize=undefined,address", "-fno-sanitize-recover=all", *inc,
                             "-o", str(d / "p"), str(d / "p.c"), "-lm"], capture_output=True, text=True)
        if cp.returncode:
            return "erro"
        env = dict(os.environ, ASAN_OPTIONS="detect_leaks=0", UBSAN_OPTIONS="print_stacktrace=0")
        try:
            rp = subprocess.run([str(d / "p")], capture_output=True, text=True, timeout=timeout, env=env)
        except subprocess.TimeoutExpired:
            return "timeout"
        if "runtime error:" in rp.stderr or "AddressSanitizer" in rp.stderr:
            return "ub"
        return "limpo" if rp.returncode == 0 else "erro"
    finally:
        shutil.rmtree(d, ignore_errors=True)



def san_com_retry(src: str, inc: list[str], timeout: int, opt: str, retry_o2: bool) -> str:
    """san_nativo com repetição a -O2 quando o primeiro nível estoura o tempo. SÓ um relatório de UB é aproveitado da repetição:
    o sanitizer instrumenta antes de otimizar, então o primeiro relatório é uma testemunha de UB em qualquer nível. Uma execução
    limpa a -O2 NÃO conta como 'limpo' (o resultado continua 'timeout', classe máxima B)."""
    r = san_nativo(src, inc, timeout, opt)
    if r == "timeout" and retry_o2 and opt != "-O2" and san_nativo(src, inc, timeout, "-O2") == "ub":
        return "ub"
    return r


FALHA = re.compile(r"FAILED\s+\[[^\]]+\]\s+line\s+\d+\s+(\S+)")     # o ESBMC alinha o nº da linha com espaços variáveis


def falhas_do_log(out: str) -> list[str]:
    return FALHA.findall(out)


def cmd_esbmc(f: Path, inc: list[str], solver: str, unwind: int, timeout: int, flags: str = BASE_FLAGS) -> list[str]:
    cmd = ["esbmc", "-D__EQB_VERIF__", *inc, *flags.split(), solver, str(f), "--unwind", str(unwind), "--timeout", f"{timeout}s"]
    if MEM_MB > 0 and shutil.which("prlimit"):
        cmd = ["prlimit", f"--as={MEM_MB * 1024 * 1024}"] + cmd      # estourou o limite: o ESBMC falha (ERRO) em vez de derrubar a máquina
    return cmd


def esbmc(f: Path, inc: list[str], solver: str, unwind: int, timeout: int, log: Path | None = None,
          flags: str = BASE_FLAGS) -> tuple[str, list[str]]:
    """(resultado, asserções que falharam). O log completo é gravado quando o resultado não é SUCCESSFUL."""
    if not shutil.which("esbmc"):
        return "ERRO", []
    try:
        cp = subprocess.run(cmd_esbmc(f, inc, solver, unwind, timeout, flags), capture_output=True, text=True, timeout=timeout + 30)
    except subprocess.TimeoutExpired:
        return "timeout", []
    out = cp.stdout + cp.stderr
    falhas = falhas_do_log(out)
    if "VERIFICATION SUCCESSFUL" in out:
        return "SUCCESSFUL", []
    if log is not None:
        log.write_text(out, encoding="utf-8")
    if "VERIFICATION FAILED" in out:
        if falhas and all(x == "unwinding" for x in falhas):
            return "UNWIND", falhas                        # só o limite --unwind foi excedido; não há contraexemplo de valores
        return "FAILED", falhas
    return ("timeout" if ("Timed out" in out or "timeout" in out.lower()) else "ERRO"), []


def um_par(r: dict, a: argparse.Namespace) -> dict:
    pid = r["pair_id"]
    inc = [f"-I{a.rt}", f"-I{a.gen}"]
    t0 = time.time()
    lab = "equivalent" if r["truth_label"] else "not_equivalent"
    p1, p2 = r["program_1_code"], r["program_2_code"]
    tok_eq = T.toks(p1) == T.toks(p2)
    nat, ptrg = "ERRO", set()
    try:
        src, _, _ = M.build(p1, p2)
        f = a.workdir / f"miter_{pid}.c"
        f.write_text(src, encoding="utf-8")
        cp = subprocess.run(["clang", "-w", a.opt_nat, *inc, "-o", str(f.with_suffix("")), str(f), "-lm"], capture_output=True, text=True)
        if cp.returncode == 0:
            try:
                rp = subprocess.run([str(f.with_suffix(""))], capture_output=True, text=True, timeout=a.timeout_nat)
                ptrg = {x.split()[1] for x in rp.stdout.splitlines() if x.startswith("PTRG")}
                nat = "igual" if "MITER igual" in rp.stdout else "DIFERENTE"
            except subprocess.TimeoutExpired:
                nat = "timeout"
    except Exception as e:                                  # miter não construído
        nat = "ERRO"
        print(f"par {pid}: {e}", file=sys.stderr)
    z3 = bw = None
    unw = a.unwind
    falhas: list[str] = []
    ubi: dict = {}
    div: dict = {}
    t_div = 0.0
    rodar_eq = True
    if a.ub and nat != "ERRO" and not a.so_nativo:
        for X, src_x in (("A", p1), ("B", p2)):
            ubi[X] = {"z3": None, "bw": None, "nat": "erro"}
            try:
                fx, _, _ = M.build(p1, p2, inc=inc, virgula=True, solo=X)
                f = a.workdir / f"miter_{pid}_ub{X}.c"
                f.write_text(fx, encoding="utf-8")
                for u in [a.unwind] + [u for u in (2000, 8000) if u > a.unwind]:
                    z, _ = esbmc(f, inc, "--z3", u, a.timeout, a.workdir / f"esbmc_{pid}_ub{X}_z3.log", flags=UB_FLAGS)
                    if z != "UNWIND":
                        break
                ubi[X]["z3"] = z
                if a.segundo and z == "SUCCESSFUL":
                    ubi[X]["bw"], _ = esbmc(f, inc, "--bitwuzla", u, a.timeout, a.workdir / f"esbmc_{pid}_ub{X}_bw.log", flags=UB_FLAGS)
                sx, _, _ = M.build(p1, p2, solo=X)               # execução nativa: programa original (sem a normalização do ESBMC)
                ubi[X]["nat"] = san_com_retry(sx, inc, a.timeout_nat, a.opt_nat, getattr(a, "ub_o2", False))
            except Exception as e:
                ubi[X]["z3"] = "ERRO"
                print(f"par {pid}: UB {X}: {e}", file=sys.stderr)
        sa, sb = (estado_ub(ubi[X]["z3"], ubi[X]["bw"], ubi[X]["nat"]) for X in ("A", "B"))
        if getattr(a, "tab_div", None):                  # divergência: lado cuja consulta de UB ficou sem resposta (UNWIND, timeout ou ERRO)
            for X in ("A", "B"):
                spec = a.tab_div.get((pid, X))
                if spec is not None and ubi[X]["z3"] in ("UNWIND", "timeout", "ERRO"):
                    t1 = time.time()
                    div[X] = D.certificar(a.workdir / f"miter_{pid}_ub{X}.c", spec, inc, a.workdir / f"div_{pid}_{X}",
                                          a.timeout_div, a.gate_n, a.gate_t)
                    t_div += time.time() - t1
                    if div[X]["estado"] == "diverge":
                        if X == "A":
                            sa = "diverge"
                        else:
                            sb = "diverge"
        rodar_eq = precisa_equiv(sa, sb)
    if nat != "ERRO" and not a.so_nativo and rodar_eq:
        try:
            src, _, _ = M.build(p1, p2, skip=ptrg, checks="todos", inc=inc, campo=True, virgula=True)
            f = a.workdir / f"miter_{pid}_esbmc.c"
            f.write_text(src, encoding="utf-8")
            for unw in [a.unwind] + [u for u in (2000, 8000) if u > a.unwind]:      # escalona só se a única falha for o desenrolamento
                z3, falhas = esbmc(f, inc, "--z3", unw, a.timeout, a.workdir / f"esbmc_{pid}_z3.log")
                if z3 != "UNWIND":
                    break
            if a.segundo and z3 in ("SUCCESSFUL", "FAILED"):
                bw, _ = esbmc(f, inc, "--bitwuzla", unw, a.timeout, a.workdir / f"esbmc_{pid}_bw.log")
        except Exception as e:
            z3 = "ERRO"
            print(f"par {pid}: {e}", file=sys.stderr)
    v, c, m = veredito(nat, z3, bw)
    if a.so_nativo:
        v, c, m = "so_nativo", "", "somente execução nativa (ESBMC não executado)"
    if unw != a.unwind:
        m += f" [unwind {unw}]"
    if falhas and v == "inconclusive":
        m += f" [asserções: {', '.join(dict.fromkeys(falhas))[:80]}]"
    row = {"pair": pid, "rotulo": lab, "nativo": nat, "esbmc_z3": z3 or "-", "esbmc_bw": bw or "-",
           "tempo_s": f"{time.time() - t0:.1f}", "tokens_iguais": int(tok_eq), "veredito": v, "classe": c, "motivo": m}
    if a.ub:
        row.update({"ub_a_z3": "-", "ub_a_bw": "-", "ub_a_nat": "-", "ub_b_z3": "-", "ub_b_bw": "-", "ub_b_nat": "-", "ub_estado": "-"})
        if ubi:
            for X in ("A", "B"):
                row[f"ub_{X.lower()}_z3"], row[f"ub_{X.lower()}_bw"], row[f"ub_{X.lower()}_nat"] = (ubi[X]["z3"] or "-", ubi[X]["bw"] or "-", ubi[X]["nat"])
            row["ub_estado"] = f"A={sa} B={sb}"
            eq = (v, c, m) if rodar_eq and nat != "ERRO" else None
            v2, c2, m2 = compor_ub(sa, sb, eq)
            if unw != a.unwind and rodar_eq:
                m2 += f" [unwind {unw}]"
            row.update({"veredito": v2, "classe": c2, "motivo": m2})
        if getattr(a, "tab_div", None) is not None:
            row.update({"div_a": div.get("A", {}).get("estado", "-"), "div_b": div.get("B", {}).get("estado", "-"),
                        "tempo_div_s": f"{t_div:.1f}", "chamadas_llm": 0})      # este lote não usa LLM (conferido em main)
            for X in ("A", "B"):
                if X in div and div[X]["estado"] != "diverge":
                    row["motivo"] += f" [div {X}: {div[X]['estado']}: {div[X]['detalhe']}]"
    return row


def resumo(rows: list[dict]) -> None:
    from collections import Counter
    n = len(rows)
    print(f"\n==== resumo: {n} pares ====")
    cv = Counter((r["veredito"] + (" " + r["classe"] if r["classe"] else "")) for r in rows)
    for k, v in sorted(cv.items()):
        print(f"  {k:<20}{v:>5}")
    print("\n  matriz (linhas = rótulo, colunas = veredito):")
    cols = ["equivalent", "not_equivalent", "inconclusive", "not_proven"]
    print(f"  {'':<16}" + "".join(f"{c:>16}" for c in cols))
    for lab in ("equivalent", "not_equivalent"):
        print(f"  {lab:<16}" + "".join(f"{sum(1 for r in rows if r['rotulo'] == lab and r['veredito'] == c):>16}" for c in cols))
    fe = [r for r in rows if r["rotulo"] == "not_equivalent" and r["veredito"] == "equivalent"]
    fd = [r for r in rows if r["rotulo"] == "equivalent" and r["veredito"] == "not_equivalent"]
    print(f"\n  veredito 'equivalent' contra rótulo 'not_equivalent': {len(fe)}  (todos com execução nativa igual)")
    print(f"     dos quais com os dois programas idênticos em tokens: {sum(r['tokens_iguais'] for r in fe)}  pares: {[r['pair'] for r in fe][:40]}")
    print(f"  veredito 'not_equivalent' contra rótulo 'equivalent' (falso negativo contra o rótulo): {len(fd)}  pares: {[r['pair'] for r in fd][:40]}")
    inc = [r for r in rows if r["veredito"] in ("inconclusive", "not_proven")]
    print(f"\n  inconclusive/not_proven: {len(inc)}")
    for mot, k in Counter(r["motivo"] for r in inc).most_common(8):
        print(f"     {k:>4}  {mot}")
    if rows and "ub_estado" in rows[0]:
        print("\n  estados de UB (A, B):")
        for k, v in Counter(r["ub_estado"] for r in rows).most_common():
            print(f"     {v:>4}  {k}")
    ts = sorted(float(r["tempo_s"]) for r in rows)
    if ts:
        print(f"\n  tempo por par: mediana {ts[len(ts)//2]:.1f}s, máximo {ts[-1]:.1f}s, total {sum(ts):.0f}s (soma dos pares)")


def resumo_div(rows: list[dict], delta_llm: int | None) -> None:
    """Tempo por par e chamadas de LLM por par (o lote não usa LLM: delta de var/llm/calls.jsonl confere isso)."""
    if not rows or "chamadas_llm" not in rows[0]:
        return
    com_div = [r for r in rows if r.get("div_a", "-") != "-" or r.get("div_b", "-") != "-"]
    print(f"\n==== divergência: {len(com_div)} pares com certificado tentado ====")
    for r in com_div:
        print(f"  par {int(r['pair']):>3}  A={r['div_a']:<14} B={r['div_b']:<14} -> {r['veredito']} {r['classe']}  "
              f"tempo {r['tempo_s']}s (certificado {r['tempo_div_s']}s)  chamadas LLM {r['chamadas_llm']}")
    tot = sum(int(r["chamadas_llm"]) for r in rows)
    print(f"\n  chamadas de LLM: {tot} no total ({sum(1 for r in rows if int(r['chamadas_llm']))} pares com alguma)")
    if delta_llm is None:
        print("  conferência: var/llm/calls.jsonl não existe (nenhuma chamada registrada)")
    else:
        print(f"  conferência: var/llm/calls.jsonl variou em {delta_llm} linhas durante o lote" + ("" if delta_llm == 0 else "  <-- ATENÇÃO: outro processo escreveu no log de LLM"))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("dados", type=Path)
    ap.add_argument("--rt", default="csmith_rt/runtime")
    ap.add_argument("--gen", default="csmith_gen")
    ap.add_argument("--workdir", type=Path, default=Path("lote"))
    ap.add_argument("--csv", type=Path, default=Path("lote.csv"))
    ap.add_argument("--faixa", default="", help="ex.: 0:50 (índices de pair_id); vazio = todos")
    ap.add_argument("--pairs", default="", help="lista de pair_id separados por vírgula (tem prioridade sobre --faixa)")
    ap.add_argument("--unwind", type=int, default=500)
    ap.add_argument("--timeout", type=int, default=300, help="timeout do ESBMC (s)")
    ap.add_argument("--timeout-nat", dest="timeout_nat", type=int, default=30, help="timeout da execução nativa do miter (s)")
    ap.add_argument("--opt-nat", dest="opt_nat", default="-O0", help="nível de otimização do clang na execução nativa")
    ap.add_argument("--ub", action="store_true", help="etapa de UB do MAFEC (ub_a/ub_b no ESBMC + UBSan/ASan nativo) antes da equivalência")
    ap.add_argument("--ub-o2", dest="ub_o2", action="store_true", help="com --ub: repete a -O2 o sanitizer que estourou o tempo (só um UB reportado é aproveitado)")
    ap.add_argument("--mem-esbmc", dest="mem_esbmc", type=int, default=0, help="limite de memória por processo do ESBMC, em MB (0 = sem limite); estourar vira ERRO (sem resposta), não derruba o lote")
    ap.add_argument("--div", type=Path, default=None, help="CSV de certificados de divergência (requer --ub); ver scripts/equibench_div.py")
    ap.add_argument("--timeout-div", dest="timeout_div", type=int, default=900, help="timeout de cada consulta ESBMC do certificado (s)")
    ap.add_argument("--gate-n", dest="gate_n", type=int, default=1000000, help="chegadas ao rótulo conferidas no gate nativo")
    ap.add_argument("--gate-t", dest="gate_t", type=int, default=180, help="timeout do gate nativo (s)")
    ap.add_argument("--so-nativo", dest="so_nativo", action="store_true", help="só a execução nativa, sem ESBMC (triagem rápida)")
    ap.add_argument("--sem-segundo", dest="segundo", action="store_false", help="não roda o Bitwuzla (tudo que provar fica classe B)")
    ap.add_argument("-j", type=int, default=4, help="pares em paralelo")
    ap.add_argument("--retomar", action="store_true", help="pula pares que já estão no CSV")
    a = ap.parse_args()
    global MEM_MB
    MEM_MB = a.mem_esbmc
    if a.div and not a.ub:
        sys.exit("erro: --div precisa de --ub")
    a.tab_div = D.carregar_tabela(a.div) if a.div else None
    raiz_repo = Path(__file__).resolve().parents[1]
    llm0 = D.contar_chamadas_llm(raiz_repo)
    if MEM_MB and not shutil.which("prlimit"):
        sys.exit("erro: --mem-esbmc precisa do comando prlimit (util-linux)")
    import pyarrow.parquet as pq
    rows = {r["pair_id"]: r for r in pq.read_table(a.dados).to_pylist()}
    ids = sorted(rows)
    if a.pairs:
        ids = [int(x) for x in a.pairs.split(",")]
    elif a.faixa:
        lo, hi = (int(x) for x in a.faixa.split(":"))
        ids = [i for i in ids if lo <= i < hi]
    a.workdir.mkdir(parents=True, exist_ok=True)
    feitos: list[dict] = []
    if a.retomar and a.csv.exists():
        feitos = [{**r, "pair": int(r["pair"]), "tokens_iguais": int(r["tokens_iguais"])} for r in csv.DictReader(a.csv.open(encoding="utf-8"))]
        ids = [i for i in ids if i not in {r["pair"] for r in feitos}]
    novo = not a.csv.exists() or not a.retomar
    lock = threading.Lock()
    fh = a.csv.open("w" if novo else "a", newline="", encoding="utf-8")
    w = csv.DictWriter(fh, fieldnames=CAMPOS_DIV if a.div else (CAMPOS_UB if a.ub else CAMPOS))
    if novo:
        w.writeheader()
    out = list(feitos)
    print(f"{len(ids)} pares a rodar com {a.j} em paralelo (já feitos: {len(feitos)})", file=sys.stderr)
    with ThreadPoolExecutor(max_workers=a.j) as ex:
        futs = {ex.submit(um_par, rows[i], a): i for i in ids}
        for k, fu in enumerate(as_completed(futs), 1):
            r = fu.result()
            with lock:
                w.writerow(r)
                fh.flush()
                out.append(r)
            print(f"[{k}/{len(ids)}] par {r['pair']:>3} {r['rotulo']:<15} nativo={r['nativo']:<9} z3={r['esbmc_z3']:<10} bw={r['esbmc_bw']:<10} -> {r['veredito']} {r['classe']}", file=sys.stderr)
    fh.close()
    resumo(sorted(out, key=lambda r: r["pair"]))
    llm1 = D.contar_chamadas_llm(raiz_repo)
    resumo_div(sorted(out, key=lambda r: r["pair"]), None if llm0 is None or llm1 is None else llm1 - llm0)


if __name__ == "__main__":
    main()
