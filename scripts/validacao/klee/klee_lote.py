#!/usr/bin/env python3
"""Roda o KLEE (roda_klee.sh) nos harness STEP de todas as phi e grava klee_step.csv."""
import argparse, csv, collections, glob, os, re, subprocess, time

ap = argparse.ArgumentParser()
ap.add_argument("--modelo", default="claude")   # outro modelo: entradas e saidas com sufixo _<modelo>
MODELO = ap.parse_args().modelo
SUF = "" if MODELO == "claude" else "_" + MODELO

D = os.path.expanduser("~/caicsc/compara/valida/klee")
P = os.path.expanduser("~/caicsc/compara/valida/phi")
REF = os.path.expanduser("~/caicsc/compara/valida/valida_phi" + SUF + ".csv")
OUT = D + "/klee_step" + SUF + ".csv"
CAMPOS = ["tag", "papel", "esperado", "klee", "completos", "parciais", "testes", "tempo_s", "concorda"]

ref = {}
for r in csv.DictReader(open(REF, encoding="utf-8")):
    if r["obrigacao"] == "step":
        tag = "%s%s_%s_t%s" % (r["pair"], r["lado"], r["modelo"], r["tentativa"])
        ref.setdefault(tag, (r["papel"], r["esbmc"]))

tags = sorted(os.path.basename(f)[: -len("_sea.c.i")]
              for f in glob.glob(P + "/*_%s_t*_step_sea.c.i" % MODELO))
tags = [t[: -len("_step")] for t in tags]            # 98B_claude_t2
feitos = set()
if os.path.exists(OUT):
    feitos = {r["tag"] for r in csv.DictReader(open(OUT, encoding="utf-8"))}
novo = not os.path.exists(OUT)
f = open(OUT, "a", newline="", encoding="utf-8")
w = csv.DictWriter(f, CAMPOS)
if novo:
    w.writeheader()

print("harness STEP encontrados: %d; ja feitos: %d" % (len(tags), len(feitos)))
for tag in tags:
    if tag in feitos:
        continue
    papel, esp = ref.get(tag, ("?", "?"))
    t0 = time.time()
    p = subprocess.run(["./roda_klee.sh", tag + "_step"], cwd=D, capture_output=True, text=True)
    s = p.stdout
    g = lambda rx: (re.search(rx, s, re.M) or [None, ""])[1]
    v = g(r"VEREDITO_KLEE=(\w+)") or "ERRO"
    res = {"TRUE_CANDIDATO": "TRUE"}.get(v, v)
    row = dict(tag=tag, papel=papel, esperado=esp, klee=res,
               completos=g(r"^KLEE: done: completed paths = (\d+)"),
               parciais=g(r"^KLEE: done: partially completed paths = (\d+)"),
               testes=g(r"^KLEE: done: generated tests = (\d+)"),
               tempo_s="%.1f" % (time.time() - t0),
               concorda="sim" if res == esp else "NAO")
    w.writerow(row); f.flush()
    print("%-16s %-3s esbmc=%-5s klee=%-13s c/p=%s/%s %6ss %s" % (
        tag, papel, esp, res, row["completos"], row["parciais"], row["tempo_s"], row["concorda"]))

f.close()
rows = list(csv.DictReader(open(OUT, encoding="utf-8")))
c = collections.Counter((r["papel"], r["klee"]) for r in rows)
print("\nRESUMO (papel, klee): contagem")
for k in sorted(c):
    print("  ", k, c[k])
print("nao concordam:", [(r["tag"], r["esperado"], r["klee"]) for r in rows if r["concorda"] != "sim"])
