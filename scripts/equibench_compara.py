"""Comparação do MAFEC com CPAchecker e UAutomizer nos pares do EquiBench (DCE) sobre o MESMO miter.

O miter é o de programa inteiro do MAFEC (equibench_miter.build): roda main_A e main_B e compara os bytes das globais
comuns (campo a campo quando há bitfield) e a sequência de escritas em csmith_sink_. Para os verificadores do SV-COMP
a asserção do ESBMC vira `if (!(c)) reach_error();` e o arquivo é pré-processado (autocontido, sem -I). Os programas do
Csmith não têm entrada, então não há __VERIFIER_nondet_*. Propriedade: unreach-call (reach_error inalcançável).

Veredito de cada ferramenta: TRUE (miter nunca falha = equivalentes no observável), FALSE (reach_error alcançável),
UNKNOWN, TIMEOUT, ERRO. Referências: (1) execução nativa do miter (o programa é determinístico, então ela DECIDE o miter);
(2) rótulo do EquiBench. Falso positivo (FP) = TRUE com nativo DIFERENTE; falso negativo (FN) = FALSE com nativo igual.
Sanidade: o .i pré-processado é compilado com um reach_error de teste e executado; tem de concordar com o nativo.

Uso (de $MAFEC_WORKSPACE/equibench):
  python $MAFEC_WORKSPACE/mafec/scripts/equibench_compara.py DCE_0000.parquet --pairs 0,1,2 --rt csmith_rt/runtime --gen csmith_gen \
      --uaut-dir $UAUTOMIZER_DIR --out compara_piloto.csv
  --dry-run só gera os miters e confere a sanidade (sem rodar os verificadores).  --resumo CSV  imprime as tabelas.
"""
from __future__ import annotations

import argparse
import csv
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import equibench_miter as M  # noqa: E402

FERRAMENTAS = ("cpachecker", "uautomizer")
SPEC = "CHECK( init(main()), LTL(G ! call(reach_error())) )\n"
ESBMC_EQB = "#define EQB(c, m) __ESBMC_assert((c), (m))"
SV_EQB = "#define EQB(c, m) do { if (!(c)) reach_error(); } while (0)"
# tipos que o GCC aceita como embutidos (vêm dos cabeçalhos da glibc) e o parser do UAutomizer não conhece
FLOATN = {"_Float128": "long double", "_Float64x": "long double", "_Float32x": "double", "_Float64": "double",
          "_Float32": "float", "_Float16": "float"}
RX_FLOATN = re.compile(r"\b(" + "|".join(FLOATN) + r")\b")
# memcmp é função de biblioteca sem corpo para os verificadores do SV-COMP (resultado livre => falso FALSE): usa-se uma versão própria
MEMCMP = ("static int __eqb_memcmp(const void *a, const void *b, unsigned long n) {\n"
          "  const unsigned char *x = (const unsigned char *)a, *y = (const unsigned char *)b;\n"
          "  for (unsigned long i = 0; i < n; i++) { if (x[i] != y[i]) return x[i] < y[i] ? -1 : 1; }\n  return 0;\n}\n")
STUB = '#include <stdio.h>\n#include <stdlib.h>\nvoid reach_error(void) { puts("REACH_ERROR"); exit(7); }\n'
COLUNAS = ["pair", "rotulo", "nativo", "ptrg", "sanidade", "gera_erro"] + [c for t in FERRAMENTAS for c in (t, f"{t}_s", f"{t}_obs")]


RX_MEMCMP = re.compile(r"\bmemcmp\(\(const void \*\)&(g_\d+)_A, \(const void \*\)&\1_B, sizeof\(\1_A\)\) == 0")


def igual_sv(tipos: "M.Tipos", g: str, a: str, b: str, limite: int = 3000) -> str | None:
    """Igualdade por tipo para os verificadores (só no executor): como Tipos.igualdade, mas ponteiro compara o VALOR do
    ponteiro (é o que o memcmp do miter do MAFEC compara: os mesmos bytes). O Tipos.igualdade do MAFEC descarta ponteiros,
    o que deixaria o memcmp byte a byte, que o CPAchecker modela mal (devolve um byte livre => falso negativo)."""
    import itertools
    out: list[str] = []

    def elem(base: str, x: str, y: str) -> None:
        if len(out) > limite:
            return
        if base in tipos.rec:
            for nome, t, _bf in tipos.rec[base]:
                if nome:
                    tipo(t, f"{x}.{nome}", f"{y}.{nome}")
        elif re.search(r"\b(float|double)\b", base):
            out.append(f"memcmp((const void *)&{x}, (const void *)&{y}, sizeof({x})) == 0")
        else:
            out.append(f"({x} == {y})")

    def tipo(q: str, x: str, y: str) -> None:
        base, dims, ptr = tipos.partes(q)
        for idx in itertools.product(*[range(d) for d in dims]):
            suf = "".join(f"[{i}]" for i in idx)
            if ptr:
                out.append(f"((const void *)({x}{suf}) == (const void *)({y}{suf}))")
            else:
                elem(base, x + suf, y + suf)

    tipo(tipos.glob[g], a, b)
    return None if len(out) > limite or not out else " && ".join(out)


def tipada(src: str, a: str, inc: list[str]) -> str:
    """Adaptação SÓ dos verificadores do SV-COMP (o miter do MAFEC não muda): onde o miter compara uma global com memcmp, usa a
    igualdade por tipo (campo a campo). O CPAchecker não modela a releitura byte a byte de um objeto tipado (devolve um byte livre)."""
    try:
        tipos = M.Tipos(a, inc)
    except Exception:  # noqa: BLE001
        return src

    def troca(m: re.Match) -> str:
        g = m.group(1)
        eq = igual_sv(tipos, g, f"{g}_A", f"{g}_B") if g in tipos.glob else None
        return f"({eq})" if eq else m.group(0)
    return RX_MEMCMP.sub(troca, src)


def gera_sv(a: str, b: str, inc: list[str], d: Path, pid: int) -> dict:
    """Gera miter_<pid>.c (nativo) e miter_<pid>.i (SV-COMP). Devolve nativo, ptrg, sanidade, caminho do .i e erro."""
    out = {"nativo": "-", "ptrg": 0, "sanidade": "-", "i": None, "erro": ""}
    src0, _, _ = M.build(a, b)
    f0 = d / f"nat_{pid}.c"
    f0.write_text(src0, encoding="utf-8")
    exe0 = d / f"nat_{pid}"
    cp = subprocess.run(["clang", "-w", "-O0", *inc, "-o", str(exe0), str(f0), "-lm"], capture_output=True, text=True)
    ptrg: set[str] = set()
    if cp.returncode:
        out["nativo"], out["erro"] = "ERRO compil.", cp.stderr[-200:].replace("\n", " ")
    else:
        try:
            rp = subprocess.run([str(exe0)], capture_output=True, text=True, timeout=60)
            ptrg = {x.split()[1] for x in rp.stdout.splitlines() if x.startswith("PTRG")}
            out["nativo"] = "igual" if "MITER igual" in rp.stdout else "DIFERENTE"
        except subprocess.TimeoutExpired:
            out["nativo"] = "timeout"
    out["ptrg"] = len(ptrg)
    src, _, _ = M.build(a, b, skip=ptrg, checks="todos", inc=inc, campo=True, virgula=False)
    src = tipada(src, a, inc)
    if ESBMC_EQB not in src:
        out["erro"] = "miter sem a macro EQB esperada"
        return out
    src = "extern void reach_error(void);\n" + MEMCMP + src.replace(ESBMC_EQB, SV_EQB).replace("memcmp(", "__eqb_memcmp(")
    fc = d / f"miter_{pid}.c"
    fc.write_text(src, encoding="utf-8")
    fi = d / f"miter_{pid}.i"
    cp = subprocess.run(["gcc", "-E", "-P", "-D__EQB_VERIF__", *inc, str(fc), "-o", str(fi)], capture_output=True, text=True)
    if cp.returncode:
        out["erro"] = "pré-processamento: " + cp.stderr[-200:].replace("\n", " ")
        return out
    fi.write_text(RX_FLOATN.sub(lambda m: FLOATN[m.group(1)], fi.read_text(encoding="utf-8", errors="replace")), encoding="utf-8")
    out["i"] = fi
    (d / "stub.c").write_text(STUB)
    exe = d / f"san_{pid}"
    cp = subprocess.run(["gcc", "-w", "-O0", "-x", "c", str(fi), "-x", "c", str(d / "stub.c"), "-o", str(exe), "-lm"],
                        capture_output=True, text=True)
    if cp.returncode:
        out["sanidade"] = "ERRO compil."
        out["erro"] = cp.stderr[-200:].replace("\n", " ")
        return out
    try:
        rp = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
        alcancou = "REACH_ERROR" in rp.stdout
    except subprocess.TimeoutExpired:
        out["sanidade"] = "timeout"
        return out
    esperado = {"igual": False, "DIFERENTE": True}.get(out["nativo"])
    out["sanidade"] = "-" if esperado is None else ("ok" if alcancou == esperado else f"DIVERGE(reach={alcancou})")
    return out


def roda_proc(cmd: list[str], cwd: Path, limite: int, env: dict | None = None) -> tuple[str, float, bool]:
    """Executa em grupo próprio de processos e mata o grupo inteiro no estouro. -> (saída, segundos, estourou)."""
    t0 = time.time()
    p = subprocess.Popen(cmd, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         start_new_session=True, env=env)
    try:
        so, _ = p.communicate(timeout=limite)
        return so or "", time.time() - t0, False
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        so, _ = p.communicate()
        return so or "", time.time() - t0, True


def parse_cpa(out: str, estourou: bool) -> tuple[str, str]:
    m = re.search(r"Verification result:\s*(TRUE|FALSE|UNKNOWN)", out)
    if m and m.group(1) in ("TRUE", "FALSE"):
        return m.group(1), ""
    if estourou or re.search(r"time limit of \d+s has elapsed", out):    # --timelimit do CPAchecker é tempo de CPU
        return "TIMEOUT", ""
    if m:
        return "UNKNOWN", out[out.find("Verification result"):][:80].replace("\n", " ")
    return "ERRO", out.strip().splitlines()[-1][:80] if out.strip() else "sem saída"


def parse_uaut(out: str, estourou: bool) -> tuple[str, str]:
    m = re.search(r"Result:\s*\n?\s*(TRUE|FALSE|UNKNOWN|ERROR|TIMEOUT)", out)
    if m and m.group(1) in ("TRUE", "FALSE"):
        return m.group(1), ""
    if estourou or (m and m.group(1) == "TIMEOUT"):
        return "TIMEOUT", ""
    if m:
        return ("UNKNOWN" if m.group(1) == "UNKNOWN" else "ERRO"), ""
    tail = [x for x in out.splitlines() if x.strip() and not set(x.strip()) <= {"."}]
    return "ERRO", (tail[-1][:80] if tail else "sem saída")


def roda_ferramenta(t: str, fi: Path, d: Path, a: argparse.Namespace) -> tuple[str, float, str]:
    wd = (d / f"run_{t}_{fi.stem}").resolve()   # absoluto: o processo roda com cwd=wd
    wd.mkdir(exist_ok=True)
    (wd / "unreach.prp").write_text(SPEC)
    if t == "cpachecker":
        cmd = [a.cpachecker, "--svcomp26", "--64", "--spec", str(wd / "unreach.prp"), "--heap", a.heap,
               "--timelimit", f"{a.timeout}s", "--no-output-files", str(fi.resolve())]
        out, seg, est = roda_proc(cmd, wd, a.timeout + 90)
        v, obs = parse_cpa(out, est)
    else:
        cmd = ["python3", str(a.uaut_dir / "Ultimate.py"), "--spec", str(wd / "unreach.prp"), "--architecture", "64bit",
               "--file", str(fi.resolve())]
        out, seg, est = roda_proc(cmd, wd, a.timeout)
        v, obs = parse_uaut(out, est)
    (wd / "saida.txt").write_text(out[-4000:], encoding="utf-8")
    return v, seg, obs


def um_par(pid: int, r: dict, inc: list[str], a: argparse.Namespace) -> dict:
    d = a.workdir / f"p{pid}"
    d.mkdir(parents=True, exist_ok=True)
    row = {c: "" for c in COLUNAS}
    row.update(pair=pid, rotulo="equivalent" if r["truth_label"] else "not_equivalent")
    try:
        g = gera_sv(r["program_1_code"], r["program_2_code"], inc, d, pid)
    except Exception as e:  # noqa: BLE001
        row["gera_erro"] = f"{type(e).__name__}: {e}"[:200]
        return row
    row.update(nativo=g["nativo"], ptrg=g["ptrg"], sanidade=g["sanidade"], gera_erro=g["erro"])
    if g["i"] is None or a.dry_run:
        return row
    if g["sanidade"].startswith(("DIVERGE", "ERRO")):
        row["gera_erro"] = (row["gera_erro"] + " sanidade falhou: verificadores não executados").strip()
        return row
    for t in a.ferramentas:
        v, seg, obs = roda_ferramenta(t, g["i"], d, a)
        row[t], row[f"{t}_s"], row[f"{t}_obs"] = v, f"{seg:.1f}", obs
    return row


def carrega(dados: Path) -> dict[int, dict]:
    if dados.suffix == ".parquet":
        import pyarrow.parquet as pq
        return {r["pair_id"]: r for r in pq.read_table(dados).to_pylist()}
    import json
    return {r["pair_id"]: r for r in (json.loads(x) for x in dados.read_text().splitlines() if x.strip())}


def certo(v: str, nat: str) -> str:
    """Compara um veredito (TRUE/FALSE ou equivalent/not_equivalent) com a execução nativa: acerto, falsa_equiv, falsa_dif, indeciso, sem_ref."""
    if nat not in ("igual", "DIFERENTE"):
        return "sem_ref"                 # nativo estourou o tempo: o miter não decide (programa que não termina)
    eq = {"TRUE": True, "equivalent": True, "FALSE": False, "not_equivalent": False}.get(v)
    if eq is None:
        return "indeciso"
    if eq and nat == "DIFERENTE":
        return "falsa_equiv"
    if not eq and nat == "igual":
        return "falsa_dif"
    return "acerto"


def placar(rows: list[dict], tempo_de) -> dict:
    """rows: dicts com 'nat' e 'v'; tempo_de(row) -> segundos ou None."""
    c = Counter(certo(r["v"], r["nat"]) for r in rows)
    ts = sorted(t for t in (tempo_de(r) for r in rows) if t is not None)
    return {"n": len(rows), **{k: c.get(k, 0) for k in ("acerto", "falsa_equiv", "falsa_dif", "indeciso", "sem_ref")},
            "tempo_total_s": round(sum(ts)), "tempo_mediano_s": round(ts[len(ts) // 2], 1) if ts else None}


def junta_mafec(rows: list[dict], mafec_csv: Path, rotulo_mafec: str, tabela: Path | None) -> None:
    mf = {int(r["pair"]): r for r in csv.DictReader(mafec_csv.open(encoding="utf-8"))}
    comuns = [r for r in rows if int(r["pair"]) in mf]
    print(f"\n== Comparação (pares em comum com {mafec_csv.name}: {len(comuns)} de {len(rows)})")
    sist: dict[str, list[dict]] = {rotulo_mafec: []}
    for t in FERRAMENTAS:
        sist[t] = []
    linhas = []
    for r in comuns:
        m = mf[int(r["pair"])]
        nat = m.get("nativo", r["nativo"])
        sist[rotulo_mafec].append({"nat": nat, "v": m["veredito"], "t": float(m.get("tempo_s") or 0) + float(m.get("tempo_div_s") or 0)})
        linha = {"pair": r["pair"], "rotulo": r["rotulo"], "nativo": nat, "mafec": m["veredito"] + (f"/{m['classe']}" if m.get("classe") else ""),
                 "mafec_s": f"{sist[rotulo_mafec][-1]['t']:.1f}"}
        for t in FERRAMENTAS:
            if r.get(t):
                sist[t].append({"nat": nat, "v": r[t], "t": float(r[f"{t}_s"] or 0)})
            linha[t], linha[f"{t}_s"] = r.get(t, ""), r.get(f"{t}_s", "")
        linhas.append(linha)
    print(f"{'sistema':<22}{'n':>4}{'acerto':>8}{'f.equiv':>9}{'f.dif':>7}{'indeciso':>10}{'sem ref.':>9}{'tempo total':>13}{'mediano':>9}")
    for nome, rs in sist.items():
        if not rs:
            continue
        p = placar(rs, lambda x: x["t"])
        print(f"{nome:<22}{p['n']:>4}{p['acerto']:>8}{p['falsa_equiv']:>9}{p['falsa_dif']:>7}{p['indeciso']:>10}{p['sem_ref']:>9}"
              f"{p['tempo_total_s']:>12}s{p['tempo_mediano_s']:>8}s")
    print("(acerto/falsas/indeciso medidos contra a execução nativa do miter; 'sem ref.' = nativo estourou o tempo)")
    if tabela:
        with tabela.open("w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(linhas[0]))
            w.writeheader()
            w.writerows(linhas)
        print(f"tabela por par: {tabela}")


def resumo(csv_path: Path, mafec_csv: Path | None = None, rotulo_mafec: str = "MAFEC (sem LLM)", tabela: Path | None = None) -> None:
    rows = list(csv.DictReader(csv_path.open(encoding="utf-8")))
    print(f"{len(rows)} pares em {csv_path}")
    print("nativo:", dict(Counter(r["nativo"] for r in rows)), "| sanidade:", dict(Counter(r["sanidade"] for r in rows)))
    for t in FERRAMENTAS:
        if not any(r.get(t) for r in rows):
            continue
        print(f"\n== {t}")
        c = Counter((r[t], r["nativo"]) for r in rows if r.get(t))
        for (v, n), k in sorted(c.items()):
            tag = ""
            if v == "TRUE" and n == "DIFERENTE":
                tag = "  <- FALSA EQUIVALENCIA"
            elif v == "FALSE" and n == "igual":
                tag = "  <- falso negativo"
            print(f"  {v:<8} nativo={n:<10} {k:>4}{tag}")
        c2 = Counter((r[t], r["rotulo"]) for r in rows if r.get(t))
        print("  vs rótulo:", {f"{v}/{l}": k for (v, l), k in sorted(c2.items())})
        ts = [float(r[f"{t}_s"]) for r in rows if r.get(f"{t}_s")]
        if ts:
            print(f"  tempo: soma {sum(ts):.0f}s, média {sum(ts) / len(ts):.1f}s, máx {max(ts):.0f}s")
    if mafec_csv:
        junta_mafec(rows, mafec_csv, rotulo_mafec, tabela)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("dados", nargs="?", type=Path)
    ap.add_argument("--pairs", default="", help="pair_id separados por vírgula")
    ap.add_argument("--todos", action="store_true")
    ap.add_argument("--menores", type=int, default=0, help="entre os pares selecionados, só os N de menor tamanho (código A + B)")
    ap.add_argument("--rt", default="csmith_rt/runtime")
    ap.add_argument("--gen", default="csmith_gen")
    ap.add_argument("--workdir", type=Path, default=Path("compara_work"))
    ap.add_argument("--out", type=Path, default=Path("compara.csv"))
    ap.add_argument("--ferramentas", default=",".join(FERRAMENTAS))
    ap.add_argument("--cpachecker", default="cpachecker")
    ap.add_argument("--uaut-dir", type=Path, default=Path(os.environ.get("UAUTOMIZER_DIR", os.path.join(os.environ.get("MAFEC_WORKSPACE", os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))), "compara", "uautomizer", "UAutomizer-linux"))).expanduser())
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--heap", default="2000M")
    ap.add_argument("-j", type=int, default=2)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--retomar", action="store_true", help="mantém linhas completas de --out e refaz o resto")
    ap.add_argument("--resumo", type=Path, default=None)
    ap.add_argument("--mafec-csv", type=Path, default=None, help="CSV do MAFEC (pair,nativo,veredito,classe,tempo_s,...) para juntar ao resumo")
    ap.add_argument("--mafec-rotulo", default="MAFEC (sem LLM)")
    ap.add_argument("--tabela", type=Path, default=None, help="com --mafec-csv: grava a tabela por par")
    ap.add_argument("--amostra", type=int, default=0, help="sorteia N pares dos selecionados, estratificado por rótulo (reprodutível com --semente)")
    ap.add_argument("--semente", type=int, default=0)
    a = ap.parse_args()
    if a.resumo:
        resumo(a.resumo, a.mafec_csv, a.mafec_rotulo, a.tabela)
        return
    if a.dados is None:
        ap.error("informe o parquet/jsonl dos dados")
    a.ferramentas = [t for t in a.ferramentas.split(",") if t]
    for t in a.ferramentas:
        if t not in FERRAMENTAS:
            ap.error(f"ferramenta desconhecida: {t}")
    if not a.dry_run:
        if "cpachecker" in a.ferramentas and not shutil.which(a.cpachecker):
            ap.error("cpachecker não encontrado (use --cpachecker)")
        if "uautomizer" in a.ferramentas and not (a.uaut_dir / "Ultimate.py").exists():
            ap.error(f"Ultimate.py não está em {a.uaut_dir} (use --uaut-dir)")
    rows = carrega(a.dados)
    pids = sorted(rows) if a.todos else [int(x) for x in a.pairs.split(",") if x]
    if not pids:
        ap.error("use --pairs ou --todos")
    if a.amostra:
        import random
        rng = random.Random(a.semente)
        grupos: dict[bool, list[int]] = {}
        for k in pids:
            grupos.setdefault(bool(rows[k]["truth_label"]), []).append(k)
        esc: list[int] = []
        for g, ks in sorted(grupos.items()):
            n = max(1, round(a.amostra * len(ks) / len(pids)))
            esc += rng.sample(sorted(ks), min(n, len(ks)))
        pids = sorted(esc)
        print(f"amostra (semente {a.semente}, {len(pids)} pares):", ",".join(str(k) for k in pids))
    if a.menores:
        pids = sorted(pids, key=lambda k: (len(rows[k]["program_1_code"]) + len(rows[k]["program_2_code"]), k))[:a.menores]
        print("pares escolhidos (menores):", ",".join(str(k) for k in sorted(pids)))
    a.workdir = a.workdir.resolve()
    a.uaut_dir = a.uaut_dir.expanduser().resolve()
    a.workdir.mkdir(parents=True, exist_ok=True)
    feitos: dict[int, dict] = {}
    if a.retomar and a.out.exists():
        for r in csv.DictReader(a.out.open(encoding="utf-8")):
            ok = a.dry_run or all(r.get(t) for t in a.ferramentas) or r.get("gera_erro")
            if ok:
                feitos[int(r["pair"])] = r
    inc = [f"-I{a.rt}", f"-I{a.gen}"]
    lock = threading.Lock()

    def grava() -> None:
        with a.out.open("w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=COLUNAS)
            w.writeheader()
            for k in sorted(feitos):
                w.writerow({c: feitos[k].get(c, "") for c in COLUNAS})

    def tarefa(pid: int) -> None:
        row = um_par(pid, rows[pid], inc, a)
        with lock:
            feitos[pid] = row
            grava()
            extra = " ".join(f"{t}={row[t] or '-'}({row[f'{t}_s'] or '-'}s)" for t in a.ferramentas)
            print(f"par {pid:>3} rótulo={row['rotulo']:<14} nativo={row['nativo']:<10} san={row['sanidade']:<6} {extra} {row['gera_erro'][:60]}",
                  flush=True)

    todo = [p for p in pids if p not in feitos]
    print(f"{len(todo)} pares a processar ({len(pids) - len(todo)} já feitos); -j {a.j}; timeout {a.timeout}s")
    with ThreadPoolExecutor(max_workers=max(1, a.j)) as ex:
        list(ex.map(tarefa, todo))
    grava()
    resumo(a.out, a.mafec_csv, a.mafec_rotulo, a.tabela)


if __name__ == "__main__":
    main()
