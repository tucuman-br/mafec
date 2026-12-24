#!/usr/bin/env python3
"""Validação externa dos not_equivalent por diferença de saída: execução diferencial com gdb.
Observável: sequência de escritas em csmith_sink_ (awatch registra também escritas do mesmo valor) e código de saída.
Cada par é compilado e executado com várias combinações de compilador e nível de otimização.
Script separado: não importa nada do MAFEC."""
import argparse, csv, os, re, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor

BASE = os.environ.get("MAFEC_WORKSPACE", os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..")))
PARQ = f"{BASE}/equibench/DCE_0000.parquet"
INC = [f"-I{BASE}/equibench/csmith_rt/runtime", f"-I{BASE}/equibench/csmith_gen"]
OUT = os.environ.get("VAL_OUT", f"{BASE}/compara/valida")

GDB_CMDS = """set pagination off
set confirm off
set disable-randomization on
awatch csmith_sink_
commands
silent
printf "S %lu\\n", csmith_sink_
continue
end
run
"""

def compila(fonte, binario, cfg):
    cc, otim = cfg.split("-", 1)
    p = subprocess.run([cc, "-" + otim, "-g", "-w", "-static", *INC, fonte, "-o", binario],
                       capture_output=True, text=True)
    return None if p.returncode == 0 else p.stderr[-200:]

def executa(binario, cmds, timeout):
    """('OK', [valores], codigo) | ('TIMEOUT', None, None) | ('ERRO', texto, None)"""
    try:
        p = subprocess.run(["gdb", "-batch", "-x", cmds, binario], capture_output=True, text=True,
                           timeout=timeout)
    except subprocess.TimeoutExpired:
        subprocess.run(["pkill", "-f", binario], capture_output=True)
        return "TIMEOUT", None, None
    out = p.stdout + p.stderr
    vals = [int(m) for m in re.findall(r"^S (\d+)$", out, re.M)]
    m = re.search(r"exited with code (\d+)", out)
    if m:
        cod = int(m.group(1))
    elif "exited normally" in out:
        cod = 0
    else:
        return "ERRO", out[-200:], None
    return "OK", vals, cod

def um(par_dir, cfg, timeout):
    """Compara A e B numa configuração. Devolve (estado, detalhe)."""
    cmds = f"{par_dir}/sink.gdb"
    open(cmds, "w").write(GDB_CMDS)
    res = {}
    for lado in ("A", "B"):
        b = f"{par_dir}/{lado}.{cfg}"
        e = compila(f"{par_dir}/{lado}.c", b, cfg)
        if e:
            return "ERRO_COMPILACAO", f"{lado}: {e}"
        res[lado] = executa(b, cmds, timeout)
    (ea, va, ca), (eb, vb, cb) = res["A"], res["B"]
    if ea != "OK" or eb != "OK":
        return "SEM_RESULTADO", f"A={ea} B={eb}"
    if va != vb or ca != cb:
        k = next((i for i, (x, y) in enumerate(zip(va, vb)) if x != y), min(len(va), len(vb)))
        return "DIFERE", f"escritas A={len(va)} B={len(vb)} cod A={ca} B={cb} 1a diferenca na escrita {k}"
    return "IGUAL", f"escritas={len(va)} cod={ca}"

def lista_automatica():
    ne = []
    for r in csv.DictReader(open(f"{BASE}/equibench/mafec_llm_oficial_pares.csv")):
        if r["veredito"] == "not_equivalent" and r["nativo"] == "DIFERENTE":
            ne.append(int(r["pair"]))
    return ne

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pares", nargs="*", type=int)
    ap.add_argument("--auto", action="store_true", help="todos os not_equivalent com nativo=DIFERENTE (141)")
    ap.add_argument("--configs", default="gcc-O0,gcc-O2,clang-O1")
    ap.add_argument("--timeout", type=int, default=120)
    ap.add_argument("-j", type=int, default=2)
    ap.add_argument("--max", type=int, default=0, help="limita a quantidade de pares do --auto")
    ap.add_argument("--teste-dir", help="diretorio com A.c e B.c para testar uma vez")
    a = ap.parse_args()
    cfgs = a.configs.split(",")
    if a.teste_dir:
        for c in cfgs:
            print(c, um(a.teste_dir, c, a.timeout))
        return
    import pyarrow.parquet as pq
    pares = lista_automatica() if a.auto else a.pares
    if a.max:
        pares = pares[:a.max]
    linhas = {r["pair_id"]: r for r in pq.read_table(PARQ).to_pylist()}
    os.makedirs(OUT, exist_ok=True)
    caminho = f"{OUT}/valida_saida.csv"
    feitos = set()
    if os.path.exists(caminho):
        feitos = {int(r["pair"]) for r in csv.DictReader(open(caminho))}
    fh = open(caminho, "a", newline=""); w = csv.writer(fh)
    if not feitos:
        w.writerow(["pair"] + cfgs + ["conclusao", "detalhe"])
    todo = [p for p in pares if p not in feitos]
    print(f"{len(todo)} pares a processar ({len(pares) - len(todo)} ja feitos); configs {cfgs}; -j {a.j}", flush=True)

    def tarefa(par):
        d = f"{OUT}/pair_{par}"; os.makedirs(d, exist_ok=True)
        open(f"{d}/A.c", "w").write(linhas[par]["program_1_code"])
        open(f"{d}/B.c", "w").write(linhas[par]["program_2_code"])
        r = {c: um(d, c, a.timeout) for c in cfgs}
        est = [r[c][0] for c in cfgs]
        n = len(cfgs)
        if est.count("DIFERE") == n:
            con = "CONFIRMADO"
        elif "DIFERE" in est:
            con = f"NAO_ROBUSTO ({est.count('DIFERE')}/{n} configs diferem)"
        elif est.count("IGUAL") == n:
            con = "NAO_REPRODUZIDO (igual em todas)"
        else:
            con = "INCONCLUSIVO"
        det = " | ".join(f"{c}:{r[c][1]}" for c in cfgs)[:300]
        return par, [r[c][0] for c in cfgs], con, det

    with ThreadPoolExecutor(max_workers=max(1, a.j)) as ex:
        for par, est, con, det in ex.map(tarefa, todo):
            w.writerow([par] + est + [con, det]); fh.flush()
            print(f"par {par:>3} {est} {con}", flush=True)

if __name__ == "__main__":
    main()
