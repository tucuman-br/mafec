#!/usr/bin/env python3
"""mutacao_completa.py - reavalia, com o criterio completo do MAFEC, os mutantes que o ESBMC ACEITOU
no teste de mutacao (mutacao_phi.py): INIT e STEP em z3 e bitwuzla, vacuidade (z3; esperado FAILED[vacuo])
e gate nativo (clang -fsanitize=undefined,address; esperado GATE_OK). Para na primeira falha, como o MAFEC.
Entrada: o CSV de mutacao_phi.py (linhas com esbmc=ACEITA). Saida: CSV novo (nao sobrescreve).
Nao importa o mafec; so le os dados originais."""
import argparse, csv, os, shlex, shutil, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import phi_ir
from mutacao_phi import esbmc, reescreve


def gate(arq, inc, timeout):
    exe = shutil.which("clang") or shutil.which("gcc")
    if not exe:
        return "COMPILA_ERRO: sem compilador"
    b = arq + ".bin"
    r = subprocess.run([exe, "-w", "-O0", "-fsanitize=undefined,address", "-fno-sanitize-recover=all", *inc,
                        arq, "-o", b, "-lm"], capture_output=True, text=True)
    if r.returncode:
        return "COMPILA_ERRO: " + r.stderr[:160]
    try:
        p = subprocess.run([b], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return "GATE_TIMEOUT"
    if "GATE_OK" in p.stderr:
        return "GATE_OK"
    if "PHI_VIOLADO" in p.stderr:
        return "PHI_VIOLADO"
    if "runtime error" in p.stderr or "AddressSanitizer" in p.stderr:
        return "SANITIZER: " + p.stderr.strip().splitlines()[0][:120]
    return f"SAIU(rc={p.returncode})"


def um(row, a, inc):
    alvo = row["alvo"]
    phi_txt = phi_ir.read_attempt(alvo)[2]
    novo = "(" + row["phi_mutante"] + ")"
    wd = os.path.join(a.work, os.path.basename(os.path.dirname(alvo)), os.path.basename(alvo), row["mutante"])
    os.makedirs(wd, exist_ok=True)
    t0 = time.time()
    res = {"alvo": alvo, "mutante": row["mutante"], "phi_mutante": row["phi_mutante"],
           "validador": row["validador"], "z3_init": "", "z3_step": "", "bw_init": "", "bw_step": "",
           "vac": "", "gate": "", "mafec": "", "classe": ""}
    try:
        f = reescreve(alvo, phi_txt, novo, wd, modos=("init", "step", "vac", "gate"))
    except (ValueError, OSError) as e:
        res.update(mafec="HARNESS", classe="SEM_VEREDITO", gate=str(e)[:80])
        return res
    ok = True
    for chave, modo, solver in (("z3_init", "init", "z3"), ("z3_step", "step", "z3"),
                                ("bw_init", "init", "bitwuzla"), ("bw_step", "step", "bitwuzla")):
        res[chave] = esbmc(f[modo], a.unwind, inc, a.timeout, solver)
        if res[chave] != "SUCCESSFUL":
            ok = False
            break
    if ok:
        res["vac"] = esbmc(f["vac"], a.unwind, inc, a.timeout, "z3")
        ok = res["vac"] == "FAILED[vacuo]"
    if ok:
        res["gate"] = gate(f["gate"], inc, a.gate_timeout)
        ok = res["gate"] == "GATE_OK"
    res["mafec"] = "CERTIFICA" if ok else "RECUSA"
    if any(v == "SEM_ESBMC" for v in res.values()):
        res["classe"] = "SEM_VEREDITO"
    elif row["validador"] == "VALIDA":
        res["classe"] = "CONCORDA" if ok else "VALIDA_MAS_MAFEC_RECUSA"
    else:
        res["classe"] = "CONCORDA" if not ok else "INVALIDA_MAS_MAFEC_CERTIFICA"
    res["t_s"] = round(time.time() - t0, 1)
    return res


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("entrada", help="CSV de mutacao_phi.py")
    ap.add_argument("--saida", required=True)
    ap.add_argument("--work", default=None)
    ap.add_argument("--cflags", default="")
    ap.add_argument("--unwind", type=int, default=200)
    ap.add_argument("--timeout", type=int, default=900, help="timeout por chamada do ESBMC (s)")
    ap.add_argument("--gate-timeout", type=int, default=180)
    ap.add_argument("--jobs", type=int, default=3)
    a = ap.parse_args()
    if os.path.exists(a.saida):
        sys.exit(f"{a.saida} ja existe (use outro nome)")
    a.work = a.work or a.saida + ".d"
    inc = shlex.split(a.cflags)
    with open(a.entrada, encoding="utf-8") as fh:
        rows = [r for r in csv.DictReader(fh) if r["esbmc"] == "ACEITA"]
    print(f"{len(rows)} mutantes aceitos; jobs={a.jobs}")
    campos = ["alvo", "mutante", "phi_mutante", "validador", "z3_init", "z3_step", "bw_init", "bw_step",
              "vac", "gate", "mafec", "classe", "t_s"]
    cont = {}
    with open(a.saida, "w", newline="", encoding="utf-8") as fh, ThreadPoolExecutor(a.jobs) as ex:
        wr = csv.DictWriter(fh, campos, extrasaction="ignore")
        wr.writeheader()
        for r in ex.map(lambda x: um(x, a, inc), rows):
            wr.writerow(r)
            fh.flush()
            cont[r["classe"]] = cont.get(r["classe"], 0) + 1
            print(f"{r['classe']:28s} {os.path.basename(os.path.dirname(r['alvo']))}/{os.path.basename(r['alvo'])} "
                  f"{r['mutante']}: mafec={r['mafec']} z3={r['z3_init']}/{r['z3_step']} "
                  f"bw={r['bw_init']}/{r['bw_step']} vac={r['vac']} gate={r['gate']}")
    print("resumo:", cont)


if __name__ == "__main__":
    main()
