"""Piloto EquiBench (DCE): compara o ESTADO FINAL das variáveis globais dos dois programas de cada par.

Observável (versão piloto, mais fraca que a definição do EquiBench, "estados idênticos em todos os pontos
correspondentes"): ao sair, cada programa despeja em hexadecimal os bytes de TODAS as globais `g_N` e de
`csmith_sink_` (nomes do Csmith), depois da saída normal. Os dois binários são compilados sem PIE para que
valores de ponteiros coincidam. Programas determinísticos sem entrada: uma execução decide o estado final.
Limites declarados: (i) acessos `volatile` intermediários não são registrados; (ii) bytes de preenchimento
(padding) entram na comparação; (iii) execução não prova equivalência (só diferença é testemunha).
Uso: python scripts/equibench_pilot.py DCE_0000.parquet --rt csmith_rt/runtime --gen csmith_gen --n 10
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

GLOBAL = re.compile(r"\b(g_\d+|csmith_sink_)\b")
SINK_WRITE = re.compile(r"(?P<pre>(?:^|[;{}])[ \t\r\n]*)csmith_sink_[ \t]*=[ \t]*(?P<e>[^;]+);", re.M)
PRELUDE = ("static unsigned long long __eqb_h = 1469598103934665603ULL; static unsigned long __eqb_cnt;\n"
           "static inline void __eqb_log(unsigned long long v) { __eqb_h = (__eqb_h ^ v) * 1099511628211ULL; __eqb_cnt++; }\n")


def load_rows(path: Path):
    if path.suffix == ".parquet":
        import pyarrow.parquet as pq
        return pq.read_table(path).to_pylist()
    txt = path.read_text(encoding="utf-8")
    return [json.loads(x) for x in txt.splitlines() if x.strip()]


def instrument(src: str) -> tuple[str, list[str]]:
    """Despeja as globais ao sair. Palavras de 8 bytes alinhadas que apontam para a pilha, para o heap ou para a
    imagem do próprio executável (globais, código) são mascaradas: o endereço depende do layout do binário e da
    pilha, não do comportamento. Limite declarado: trocar o alvo de um ponteiro entre duas globais não é visto."""
    names = sorted(set(GLOBAL.findall(src)), key=lambda s: (len(s), s))
    src = PRELUDE + SINK_WRITE.sub(
        lambda m: m.group("pre") + "({ unsigned long long __t = (unsigned long long)(" + m.group("e") +
                  "); csmith_sink_ = __t; __eqb_log(__t); });", src)
    body = ["\n#include <stdio.h>\n#include <string.h>\n#include <unistd.h>\n"
            "static unsigned long __eqb_lo[64], __eqb_hi[64]; static int __eqb_n;\n"
            "static void __eqb_maps(void) { char exe[512]; ssize_t k = readlink(\"/proc/self/exe\", exe, sizeof exe - 1);"
            " if (k < 0) k = 0; exe[k] = 0; FILE *f = fopen(\"/proc/self/maps\", \"r\"); char l[1024]; if (!f) return;"
            " while (fgets(l, sizeof l, f) && __eqb_n < 64) { l[strcspn(l, \"\\n\")] = 0;"
            " if (strstr(l, \"[stack]\") || strstr(l, \"[heap]\") || (k > 0 && strstr(l, exe)))"
            " { unsigned long lo, hi; if (sscanf(l, \"%lx-%lx\", &lo, &hi) == 2) { __eqb_lo[__eqb_n] = lo; __eqb_hi[__eqb_n++] = hi; } } }"
            " fclose(f); }\n"
            "static int __eqb_isptr(unsigned long w) { for (int i = 0; i < __eqb_n; i++) if (w >= __eqb_lo[i] && w < __eqb_hi[i]) return 1; return 0; }\n"
            "static void __eqb_hex(const char *n, const volatile void *p, unsigned long sz)"
            "{ const volatile unsigned char *b = (const volatile unsigned char *)p; printf(\"@%s \", n);"
            " for (unsigned long i = 0; i < sz;) {"
            " if (i + 8 <= sz && (((unsigned long)(b + i)) % 8UL) == 0) { unsigned long w; memcpy(&w, (const void *)(b + i), 8);"
            " if (__eqb_isptr(w)) { printf(\"[ptr]\"); i += 8; continue; } }"
            " printf(\"%02x\", (unsigned)b[i]); i++; } printf(\"\\n\"); }",
            "__attribute__((destructor)) static void __eqb_dump(void) { __eqb_maps();"
            " printf(\"@@sink n=%lu h=%016llx\\n\", __eqb_cnt, __eqb_h);"]
    body += [f"  __eqb_hex(\"{n}\", (const volatile void *)&{n}, sizeof({n}));" for n in names]
    body.append("}\n")
    return src + "\n".join(body), names


def build_and_run(src: str, tag: str, work: Path, inc: list[str], timeout: int):
    code, names = instrument(src)
    c, exe = work / f"{tag}.c", work / tag
    c.write_text(code, encoding="utf-8")
    cp = subprocess.run(["clang", "-w", "-O0", "-no-pie", "-fno-pie", *inc, "-o", str(exe), str(c), "-lm"],
                        capture_output=True, text=True)
    if cp.returncode != 0:
        return None, names, "compilação: " + cp.stderr.strip()[-160:]
    outs = []
    for _ in range(2):                     # determinismo
        try:
            rp = subprocess.run([str(exe)], capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return None, names, f"timeout ({timeout}s)"
        outs.append((rp.returncode, rp.stdout))
    if outs[0] != outs[1]:
        return None, names, "não determinístico"
    return outs[0], names, ""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("dados", type=Path)
    ap.add_argument("--rt", default="csmith_rt/runtime")
    ap.add_argument("--gen", default="csmith_gen")
    ap.add_argument("--n", type=int, default=10, help="pares por rótulo")
    ap.add_argument("--timeout", type=int, default=10)
    ap.add_argument("--out", type=Path, default=Path("pilot.json"))
    ap.add_argument("--detalhe", action="store_true", help="mostra os bytes onde as globais divergem")
    a = ap.parse_args()
    inc = [f"-I{a.rt}", f"-I{a.gen}"]
    rows = load_rows(a.dados)
    take = {True: [], False: []}
    for r in rows:
        if len(take[bool(r["truth_label"])]) < a.n:
            take[bool(r["truth_label"])].append(r)
    sel = take[True] + take[False]
    tab, res = Counter(), []
    print(f"{'pair':>5} {'rótulo':<15}{'estado final':<14}{'globais':>8}  nota")
    with tempfile.TemporaryDirectory(prefix="eqb_pilot_") as td:
        work = Path(td)
        for r in sel:
            lab = "equivalent" if r["truth_label"] else "not_equivalent"
            o1, n1, e1 = build_and_run(r["program_1_code"], "a", work, inc, a.timeout)
            o2, n2, e2 = build_and_run(r["program_2_code"], "b", work, inc, a.timeout)
            if e1 or e2:
                est, nota = "ERRO", (e1 or e2)
            elif o1 == o2:
                est, nota = "igual", ""
            else:
                est = "diferente"
                l1, l2 = o1[1].splitlines(), o2[1].splitlines()
                pares_dif = [(x, y) for x, y in zip(l1, l2) if x != y]
                dif = [x.split()[0] for x, _ in pares_dif]
                nota = (f"saída/retorno: {o1[0]} vs {o2[0]}; " if o1[0] != o2[0] else "") + "difere em: " + ",".join(dif[:5])
                if a.detalhe and pares_dif:
                    for x, y in pares_dif[:2]:
                        k = next((i for i, (u, v) in enumerate(zip(x, y)) if u != v), 0)
                        nota += f" | {x.split()[0]} 1º=...{x[max(0, k - 8):k + 24]} 2º=...{y[max(0, k - 8):k + 24]}"
            tab[(lab, est)] += 1
            res.append({"pair_id": r["pair_id"], "label": lab, "estado": est, "globais": len(n1), "nota": nota})
            print(f"{r['pair_id']:>5} {lab:<15}{est:<14}{len(n1):>8}  {nota[:400] if a.detalhe else nota[:70]}")
    print("\nresumo (rótulo x estado final):")
    for lab in ("equivalent", "not_equivalent"):
        print(f"  {lab:<15} igual={tab[(lab, 'igual')]}  diferente={tab[(lab, 'diferente')]}  erro={tab[(lab, 'ERRO')]}")
    a.out.write_text(json.dumps({"resumo": {f"{k[0]}|{k[1]}": v for k, v in tab.items()}, "pares": res},
                                ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"gravado em {a.out}")


if __name__ == "__main__":
    main()
