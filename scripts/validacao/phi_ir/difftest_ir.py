#!/usr/bin/env python3
"""difftest_ir.py - teste DIFERENCIAL do interpretador de LLVM IR contra o gcc.

Para cada programa C:
  1. compila para LLVM IR (clang -O0) e interpreta (irsem.py), ate o rotulo
     (--label / --auto-label) ou ate o fim do programa;
  2. compila o MESMO C com o gcc -O0, com uma copia instrumentada que, no rotulo
     (ou ao sair), imprime em stderr os bytes de cada variavel global;
  3. compara global a global.
Somente leitura sobre os dados de entrada; trabalha em diretorio temporario.
Nao importa o mafec; nao le .env nem credenciais.

Uso: python3 difftest_ir.py PROG.c [...] [--label L | --auto-label] [--cflags="-I.."]
"""
import argparse, bisect, glob, os, re, subprocess, sys, tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import irsem  # noqa: E402

RE_INIT_LABEL = re.compile(r'^(\w+):\s*\{\s*__ESBMC_assert\(.*,\s*"init"\s*\)')


def auto_label(c_file):
    d = os.path.dirname(os.path.abspath(c_file))
    for init in sorted(glob.glob(os.path.join(d, "*_t*", "base_init.c"))):
        with open(init, encoding="utf-8", errors="replace") as f:
            for ln in f:
                m = RE_INIT_LABEL.match(ln)
                if m:
                    return m.group(1)
    return None


def sh(cmd, timeout=None):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def dump_code(names, label_mode):
    out = ["", "/* ---- instrumentacao do difftest ---- */",
           "void __dump_globals(void) {",
           "  const volatile unsigned char *p; unsigned long i;"]
    for n in names:
        out.append(f'  fprintf(stderr, "@@A {n} %lu\\n", (unsigned long)&{n});')
        out.append(f'  p = (const volatile unsigned char *)&{n}; fprintf(stderr, "@@G {n} ");'
                   f' for (i = 0; i < sizeof({n}); i++) fprintf(stderr, "%02x", p[i]); fprintf(stderr, "\\n");')
    out.append("}")
    if not label_mode:
        out.append("__attribute__((destructor)) static void __dump_at_exit(void) { __dump_globals(); }")
    return "\n".join(out) + "\n"


def run_one(c_file, label, entry, cflags, timeout, max_steps, verbose, cc="gcc"):
    res = {"arquivo": c_file, "status": "?", "detalhe": ""}
    with tempfile.TemporaryDirectory() as td:
        ll = os.path.join(td, "p.ll")
        r = sh(["clang", "-O0", "-S", "-emit-llvm", "-fno-discard-value-names", "-w", *cflags, "-o", ll, c_file])
        if r.returncode:
            res.update(status="ERRO_CLANG", detalhe=" | ".join([l for l in r.stderr.splitlines() if "error" in l][:3]))
            return res
        try:
            mod = irsem.load(ll)
        except irsem.Unsupported as e:
            res.update(status="UNSUPPORTED_PARSE", detalhe=str(e))
            return res
        ent = entry
        if not ent:
            ent = "main" if "main" in mod.funcs else next((n for n in mod.funcs if re.fullmatch(r"main_\w+", n)), None)
        if not ent:
            res.update(status="SEM_ENTRADA")
            return res
        mc = irsem.Machine(mod, max_steps)
        if label:
            fn = mc.find_label_func(label)
            if not fn:
                res.update(status="SEM_ROTULO", detalhe=label)
                return res
            mc.stop = (fn, label)
        try:
            mc.run_main(ent)
            stop = "fim"
        except irsem.StopAtLabel:
            stop = "rotulo"
        except irsem.ProgramExit as e:
            stop = f"exit({e.code})"
        except irsem.UB as e:
            res.update(status="UB_NO_INTERPRETADOR", detalhe=str(e))
            return res
        except irsem.Unsupported as e:
            res.update(status="UNSUPPORTED", detalhe=str(e))
            return res
        except irsem.StepLimit:
            res.update(status="LIMITE_DE_PASSOS", detalhe=str(mc.steps))
            return res
        snap = mc.snapshot()
        res["passos"] = mc.steps
        # ---- nativo ----
        with open(c_file, encoding="utf-8", errors="replace") as f:
            src = f.read()
        names = sorted(snap)
        extra = ""
        if label:
            pat = re.compile(r"(^|\n)([ \t]*)" + re.escape(label) + r"[ \t]*:")
            if not pat.search(src):
                res.update(status="ROTULO_NAO_ACHADO_NO_C", detalhe=label)
                return res
            src = pat.sub(lambda m: f"{m.group(1)}{m.group(2)}{label}: {{ __dump_globals(); exit(0); }}", src, count=1)
        if "main" not in mod.funcs:
            nparams = len(mod.funcs[ent].params)
            extra += ("int main(int argc, char **argv) { return %s(%s); }\n" %
                      (ent, "argc, argv" if nparams >= 2 else ("argc" if nparams == 1 else "")))
        src = "#include <stdio.h>\n#include <stdlib.h>\nvoid __dump_globals(void);\n" + src + "\n" + \
              dump_code(names, bool(label)) + extra
        cn = os.path.join(td, "n.c")
        with open(cn, "w") as f:
            f.write(src)
        exe = os.path.join(td, "n.out")
        r = sh([cc, "-O0", "-w", "-fno-strict-aliasing", *cflags, "-o", exe, cn, "-lm"])
        if r.returncode:
            res.update(status="ERRO_GCC", detalhe=" | ".join([l for l in r.stderr.splitlines() if "error" in l][:3]))
            return res
        try:
            nr = sh([exe], timeout=timeout)
        except subprocess.TimeoutExpired:
            res.update(status="NATIVO_TIMEOUT")
            return res
        nat, nat_addr = {}, {}
        for ln in nr.stderr.splitlines():
            if ln.startswith("@@G "):
                _, n, hx = ln.split(" ", 2)
                nat[n] = hx.strip()
            elif ln.startswith("@@A "):
                _, n, v = ln.split()
                nat_addr[n] = int(v)
        if not nat:
            res.update(status="NATIVO_SEM_DUMP", detalhe=f"rc={nr.returncode} " + nr.stderr[:120])
            return res
        iguais, difs, ausentes = 0, [], []
        nat_sorted = sorted((a, n) for n, a in nat_addr.items())
        nat_bases = [a for a, _ in nat_sorted]

        def norm_ours(v):
            if v == 0:
                return ("null",)
            i = bisect.bisect_right(mod.bases, v) - 1
            if i >= 0:
                r = mod.regs[i]
                if v <= r.base + r.size:
                    return (r.name, v - r.base)
            return ("?",)

        def norm_nat(v):
            if v == 0:
                return ("null",)
            i = bisect.bisect_right(nat_bases, v) - 1
            if i >= 0:
                n = nat_sorted[i][1]
                if n in mod.globals and v <= nat_sorted[i][0] + mod.globals[n].size:
                    return (n, v - nat_sorted[i][0])
            return ("?",)

        for n in names:
            if n not in nat:
                ausentes.append(n)
                continue
            mine, nb = snap[n], bytes.fromhex(nat[n])
            if len(mine) != len(nb):
                difs.append((n, f"tamanho {len(mine)} x {len(nb)}"))
                continue
            pf = mod.ptr_fields(mod.gtypes[n])
            pset = set()
            for o in pf:
                pset.update(range(o, o + 8))
            bad = next((f"byte {i}" for i, (x, y) in enumerate(zip(mine, nb)) if i not in pset and x != y), None)
            if bad is None:
                for o in pf:
                    if norm_ours(int.from_bytes(mine[o:o + 8], "little")) != norm_nat(int.from_bytes(nb[o:o + 8], "little")):
                        bad = f"ponteiro@{o}"
                        break
            if bad is None:
                iguais += 1
            else:
                difs.append((n, f"{bad} nosso={mine.hex()[:40]} nativo={nb.hex()[:40]}"))
        out_ok = True
        if not label:
            mine = "".join(mc.stdout)
            if mine != nr.stdout:
                out_ok = False
                res["stdout"] = "DIFERENTE"
        res.update(parou=stop, globais=len(names), iguais=iguais, difs=difs, ausentes=ausentes)
        res["status"] = "OK" if (not difs and out_ok) else "DIFERENTE"
        if verbose and difs:
            res["detalhe"] = "; ".join(f"{n}:{w}" for n, w in difs[:8])
        return res


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("arquivos", nargs="+")
    ap.add_argument("--label", default="")
    ap.add_argument("--auto-label", action="store_true")
    ap.add_argument("--skip-no-label", action="store_true",
                    help="com --auto-label, ignora programas sem tentativa de phi (sem rotulo)")
    ap.add_argument("--cc", default="gcc", help="compilador do lado nativo (gcc ou clang)")
    ap.add_argument("--entry", default="")
    ap.add_argument("--cflags", default="")
    ap.add_argument("--timeout", type=int, default=20)
    ap.add_argument("--max-steps", type=int, default=20_000_000)
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()
    cflags = a.cflags.split() if a.cflags else []
    cont = {}
    for c in a.arquivos:
        lab = a.label or (auto_label(c) if a.auto_label else None)
        if a.auto_label and a.skip_no_label and not lab:
            continue
        r = run_one(c, lab, a.entry, cflags, a.timeout, a.max_steps, a.verbose, a.cc)
        cont[r["status"]] = cont.get(r["status"], 0) + 1
        nome = os.path.relpath(c) if len(c) < 200 else c
        extra = ""
        if r["status"] in ("OK", "DIFERENTE"):
            extra = f"label={lab or '-'} parou={r['parou']} globais={r['globais']} iguais={r['iguais']} passos={r.get('passos')}"
            if r["difs"]:
                extra += " DIFS=" + ", ".join(f"{n}({w})" for n, w in r["difs"][:6])
            if r["ausentes"]:
                extra += f" ausentes_no_nativo={len(r['ausentes'])}"
            if r.get("stdout"):
                extra += " stdout=DIFERENTE"
        else:
            extra = r["detalhe"][:300]
        print(f"{r['status']:20} {nome}  {extra}")
    print("resumo:", cont)
    sys.exit(0 if set(cont) <= {"OK"} else 1)


if __name__ == "__main__":
    main()
