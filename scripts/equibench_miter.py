"""Miter de PROGRAMA INTEIRO para pares do EquiBench (DCE): os dois programas Csmith em um só arquivo.

Cada programa é renomeado por macros (g_N, func_N, tags S/U, csmith_sink_, __undefined, main -> sufixo _A / _B), roda
main_A e main_B em sequência e compara: (i) os bytes de cada global comum e (ii) a sequência de escritas em
csmith_sink_ (contagem e hash). Globais com ponteiro NÃO são comparadas (apontam para objetos distintos em A e B).
Modos: --native compila com clang e executa; --esbmc roda o ESBMC sobre o mesmo arquivo (prova até o limite --unwind,
com a verificação de desenrolamento padrão do ESBMC 8.6.0 ligada).
Uso: python scripts/equibench_miter.py DCE_0000.parquet --pairs 0,1,2 --rt csmith_rt/runtime --gen csmith_gen --esbmc
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

REN = re.compile(r"\b(g_\d+|func_\d+|csmith_sink_|__undefined|main|S\d+|U\d+)\b")
GLOB = re.compile(r"\bg_\d+\b")
SINK = re.compile(r"(?P<pre>(?:^|[;{}])[ \t\r\n]*)csmith_sink_[ \t]*=[ \t]*(?P<e>[^;]+);", re.M)
INC = re.compile(r'^[ \t]*#\s*include\s*"csmith\.h"[^\n]*$', re.M)


def pointer_globals(src: str) -> set[str]:
    """Globais declaradas com '*' antes do nome na própria declaração (aproximação por texto)."""
    out = set()
    for m in re.finditer(r"^(?:static|extern|volatile|const|struct|union|unsigned|signed|[A-Za-z_]\w*)[^;{}()]*;", src, re.M):
        decl = m.group(0).split("=")[0]
        for g in GLOB.findall(decl):
            if "*" in decl[: decl.rindex(g)]:
                out.add(g)
    return out


class Tipos:
    """Tipos das globais e campos das structs/unions via AST do clang (JSON). Serve para comparar, no ESBMC, campo a
    campo as globais que alcançam bitfields: o memcmp do ESBMC 8.6.0 falha em objetos idênticos com bitfield."""

    def __init__(self, src: str, inc: list[str]):
        import json
        self.glob: dict[str, str] = {}
        self.rec: dict[str, list[tuple[str, str]]] = {}
        self._bf: dict[str, bool] = {}
        cp = subprocess.run(["clang", "-w", "-fsyntax-only", "-Xclang", "-ast-dump=json", *inc, "-x", "c", "-"],
                            input=src, capture_output=True, text=True)
        if not cp.stdout.strip():
            raise RuntimeError("clang sem AST: " + cp.stderr[-200:])
        for n in json.loads(cp.stdout).get("inner", []):
            k, nome = n.get("kind"), n.get("name", "")
            if k == "VarDecl" and GLOB.fullmatch(nome):
                self.glob[nome] = n["type"]["qualType"]
            elif k == "RecordDecl" and n.get("completeDefinition") and re.fullmatch(r"[SU]\d+", nome):
                tag = n.get("tagUsed", "struct")
                self.rec[f"{tag} {nome}"] = [(f.get("name", ""), f["type"]["qualType"], bool(f.get("isBitfield")))
                                              for f in n.get("inner", []) if f.get("kind") == "FieldDecl"]

    @staticmethod
    def partes(q: str) -> tuple[str, list[int], bool]:
        dims = [int(x) for x in re.findall(r"\[(\d+)\]", q)]
        base = re.sub(r"\[\d*\]", "", q)
        ptr = "*" in base or "(" in base
        base = " ".join(t for t in base.split() if t not in ("const", "volatile", "restrict"))
        return base, dims, ptr

    def tem_bitfield(self, q: str, vistos: frozenset = frozenset()) -> bool:
        base, _, ptr = self.partes(q)
        if ptr or base not in self.rec or base in vistos:
            return False
        if base not in self._bf:
            self._bf[base] = any(bf or self.tem_bitfield(t, vistos | {base}) for _, t, bf in self.rec[base])
        return self._bf[base]

    def igualdade(self, g: str, a: str, b: str, limite: int = 3000) -> str | None:
        """Expressão C (conjunção) que compara a e b campo a campo; None se grande demais ou tipo desconhecido."""
        out: list[str] = []

        def elem(base: str, x: str, y: str) -> None:
            if len(out) > limite:
                return
            if base in self.rec:
                for nome, t, _bf in self.rec[base]:
                    if nome:
                        tipo(t, f"{x}.{nome}", f"{y}.{nome}")
            elif re.search(r"\b(float|double)\b", base):
                out.append(f"memcmp((const void *)&{x}, (const void *)&{y}, sizeof({x})) == 0")
            else:
                out.append(f"({x} == {y})")

        def tipo(q: str, x: str, y: str) -> None:
            base, dims, ptr = self.partes(q)
            if ptr:
                return                                   # ponteiro: aponta para objetos distintos em A e B
            import itertools
            for idx in itertools.product(*[range(d) for d in dims]):
                suf = "".join(f"[{i}]" for i in idx)
                elem(base, x + suf, y + suf)

        tipo(self.glob[g], a, b)
        return None if len(out) > limite or not out else " && ".join(out)


def prep(src: str, tag: str) -> tuple[str, set[str]]:
    src = INC.sub("", src)
    names = sorted(set(REN.findall(src)))
    ptrs = pointer_globals(src)
    src = SINK.sub(lambda m: m.group("pre") + "({ unsigned long long __t = (unsigned long long)(" + m.group("e") +
                   f"); csmith_sink_ = __t; __eqb_log{tag}(__t); }});", src)
    defs = "".join(f"#define {n} {n}_{tag}\n" for n in names)
    undefs = "".join(f"#undef {n}\n" for n in names)
    glob = {n for n in names if GLOB.fullmatch(n)}
    return f"{defs}\n{src}\n{undefs}\n", glob - ptrs


NATIVE_HELPERS = r"""
#ifndef __EQB_VERIF__
#include <unistd.h>
static unsigned long __eqb_lo[64], __eqb_hi[64]; static int __eqb_nr;
static void __eqb_maps(void) { char exe[512]; ssize_t k = readlink("/proc/self/exe", exe, sizeof exe - 1);
  if (k < 0) k = 0; exe[k] = 0; FILE *f = fopen("/proc/self/maps", "r"); char l[1024]; if (!f) return;
  while (fgets(l, sizeof l, f) && __eqb_nr < 64) { l[strcspn(l, "\n")] = 0;
    if (strstr(l, "[stack]") || strstr(l, "[heap]") || (k > 0 && strstr(l, exe)))
    { unsigned long lo, hi; if (sscanf(l, "%lx-%lx", &lo, &hi) == 2) { __eqb_lo[__eqb_nr] = lo; __eqb_hi[__eqb_nr++] = hi; } } }
  fclose(f); }
static int __eqb_isptr(unsigned long w) { for (int i = 0; i < __eqb_nr; i++) if (w >= __eqb_lo[i] && w < __eqb_hi[i]) return 1; return 0; }
static int __eqb_bad;
/* globais com palavra que aponta para pilha/heap/imagem em A ou B são ponteiros: PTRG, fora da comparação */
static void __eqb_cmp(const char *name, const void *pa, const void *pb, unsigned long n) {
  const unsigned char *x = (const unsigned char *)pa, *y = (const unsigned char *)pb; int diff = 0, ptr = 0;
  for (unsigned long i = 0; i < n;) {
    if (i + 8 <= n && (((unsigned long)(x + i)) % 8UL) == 0) { unsigned long wa, wb; memcpy(&wa, x + i, 8); memcpy(&wb, y + i, 8);
      if (__eqb_isptr(wa) || __eqb_isptr(wb)) { ptr = 1; i += 8; continue; } }
    if (x[i] != y[i]) diff = 1; i++; }
  if (ptr) printf("PTRG %s\n", name); else if (diff) { printf("DIFF %s\n", name); __eqb_bad = 1; } }
#endif
"""


VOL = re.compile(r"\bvolatile\b")
# (id_ou_literal , resto) -> (resto). O ESBMC 8.6.0 perde o alvo de um ponteiro que passa por um operador vírgula,
# como em f((g_4 , &g_12), g_8): a leitura de *p vira valor livre e o programa deixa de bater com a execução nativa.
# O operando da esquerda é só identificador, acesso a membro/elemento (a.b, a->b, a[3], a[i]) ou literal (sem efeito colateral), então descartá-lo preserva a semântica.
# Não casa chamadas nem macros (parêntese colado a identificador, ')' ou ']'), nem 'if (' e similares.
ESQ = (r"(?:[A-Za-z_]\w*(?:\s*(?:\.|->)\s*[A-Za-z_]\w*|\s*\[\s*(?:\d+|[A-Za-z_]\w*)\s*\])*|\d\w*)"
       )                                                    # id, id.campo, id->campo, id[3], id[i] (encadeáveis) ou literal: sem efeito colateral
VIRG = re.compile(r"(?<![\w\)\]])(?<!\w\s)\(\s*" + ESQ + r"\s*,\s*")


def sem_virgula(src: str) -> tuple[str, int]:
    n = 0
    while True:
        src, k = VIRG.subn("(", src)
        if not k:
            return src, n
        n += k


def build(a: str, b: str, skip: set[str] | None = None, checks: str = "todos", inc: list[str] | None = None,
          campo: bool = True, sem_volatile: bool = False, asserts: list[str] | None = None,
          dump: list[str] | None = None, virgula: bool = False, solo: str | None = None) -> tuple[str, list[str], list[str]]:
    """skip: globais a omitir (ponteiros descobertos na execução nativa). None = todas as candidatas (modo nativo).
    sem_volatile: diagnóstico; remove o qualificador volatile só do arquivo do ESBMC (a execução nativa usa o original).
    solo: "A" ou "B" gera um miter de UM programa só (consulta de UB do MAFEC: ub_a / ub_b), sem nenhuma comparação."""
    if sem_volatile:
        a, b = VOL.sub("", a), VOL.sub("", b)
    if virgula:
        (a, na), (b, nb) = sem_virgula(a), sem_virgula(b)
        print(f"normalização do ESBMC: {na} vírgulas eliminadas em A, {nb} em B", file=sys.stderr)
    sa, ga = prep(a, "A")
    sb, gb = prep(b, "B")
    if solo in ("A", "B"):
        head = ('#include "csmith.h"\n#include <stdio.h>\n#include <string.h>\n'
                "static unsigned long long __eqb_hA = 1469598103934665603ULL, __eqb_hB = 1469598103934665603ULL;\n"
                "static unsigned long __eqb_nA, __eqb_nB;\n"
                "static inline void __eqb_logA(unsigned long long v) { __eqb_hA = (__eqb_hA ^ v) * 1099511628211ULL; __eqb_nA++; }\n"
                "static inline void __eqb_logB(unsigned long long v) { __eqb_hB = (__eqb_hB ^ v) * 1099511628211ULL; __eqb_nB++; }\n")
        return head + (sa if solo == "A" else sb) + f"\nint main(void) {{\n  main_{solo}(1, 0);\n  return 0;\n}}\n", [], []
    cand = sorted(ga & gb, key=lambda s: (len(s), s))
    common = [g for g in cand if not (skip and g in skip)]
    emit = common if checks in ("todos", "globais") else []
    # diagnóstico: DUMP imprime g_N_A/g_N_B no modo nativo; asserts são asserções extras só do ESBMC (ex.: "g_8_A == 60")
    extra = []
    for g in dump or []:
        extra.append(f'#ifndef __EQB_VERIF__\n  printf("DUMP {g}_A=%lld {g}_B=%lld\\n", (long long){g}_A, (long long){g}_B);\n#endif')
    for e in asserts or []:
        extra.append(f'#ifdef __EQB_VERIF__\n  EQB(({e}), "{e}");\n#endif')
    skipped = sorted((set(GLOB.findall(a)) | set(GLOB.findall(b))) - set(common))
    tipos = None
    if campo and inc is not None and emit:
        try:
            tipos = Tipos(a, inc)
        except Exception as e:                             # sem clang/AST: volta ao memcmp para todas
            print(f"aviso: AST indisponível ({e}); usando memcmp", file=sys.stderr)
    head = ('#include "csmith.h"\n#include <stdio.h>\n#include <string.h>\n'
            "static unsigned long long __eqb_hA = 1469598103934665603ULL, __eqb_hB = 1469598103934665603ULL;\n"
            "static unsigned long __eqb_nA, __eqb_nB;\n"
            "static inline void __eqb_logA(unsigned long long v) { __eqb_hA = (__eqb_hA ^ v) * 1099511628211ULL; __eqb_nA++; }\n"
            "static inline void __eqb_logB(unsigned long long v) { __eqb_hB = (__eqb_hB ^ v) * 1099511628211ULL; __eqb_nB++; }\n"
            + NATIVE_HELPERS)
    chk = ["#ifdef __EQB_VERIF__", "#define EQB(c, m) __ESBMC_assert((c), (m))", "#endif", "int main(void) {",
           "#ifndef __EQB_VERIF__", "  __eqb_maps();", "#endif", "  main_A(1, 0); main_B(1, 0);"]
    for g in emit:
        ver = f"memcmp((const void *)&{g}_A, (const void *)&{g}_B, sizeof({g}_A)) == 0"
        if tipos and g in tipos.glob and tipos.tem_bitfield(tipos.glob[g]):
            ver = tipos.igualdade(g, f"{g}_A", f"{g}_B") or ver
        chk.append(f"#ifdef __EQB_VERIF__\n  EQB({ver}, \"{g}\");\n#else\n"
                   f"  __eqb_cmp(\"{g}\", (const void *)&{g}_A, (const void *)&{g}_B, sizeof({g}_A));\n#endif")
    chk += extra
    sink_on = checks in ("todos", "sink")
    chk += ["#ifdef __EQB_VERIF__", '  EQB(' + ('__eqb_nA == __eqb_nB && __eqb_hA == __eqb_hB' if sink_on else '1') + ', "sequencia de escritas em csmith_sink_");',
            "  return 0;", "#else",
            '  if (!(__eqb_nA == __eqb_nB && __eqb_hA == __eqb_hB)) { printf("DIFF sequencia\\n"); __eqb_bad = 1; }',
            '  if (!__eqb_bad) printf("MITER igual\\n");', "  return __eqb_bad;", "#endif", "}"]
    return head + sa + sb + "\n".join(chk) + "\n", common, skipped


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("dados", type=Path)
    ap.add_argument("--pairs", required=True, help="pair_id separados por vírgula")
    ap.add_argument("--rt", default="csmith_rt/runtime")
    ap.add_argument("--gen", default="csmith_gen")
    ap.add_argument("--workdir", type=Path, default=Path("miter_work"))
    ap.add_argument("--native", action="store_true", help="compila com clang e executa o miter")
    ap.add_argument("--esbmc", action="store_true", help="roda o ESBMC sobre o miter")
    ap.add_argument("--unwind", type=int, default=700, help="precisa cobrir o maior global (memcmp percorre bytes)")
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--checks", choices=["todos", "sink", "globais", "nenhum"], default="todos", help="o que o ESBMC compara (isola o gargalo)")
    ap.add_argument("--flags", default="--no-bounds-check --no-pointer-check --no-div-by-zero-check --z3", help="flags do ESBMC (padrão = consulta de equivalência do MAFEC)")
    ap.add_argument("--sem-campo", action="store_true", help="usa memcmp também para globais com bitfield (comportamento antigo)")
    ap.add_argument("--detalhe", action="store_true", help="mostra a propriedade violada completa do ESBMC")
    ap.add_argument("--dump", default="", help="diagnóstico: globais (ex.: g_8,g_12) cujos valores finais o modo nativo imprime em A e B")
    ap.add_argument("--assert", dest="asserts", action="append", default=[], help="diagnóstico: asserção extra só do ESBMC (ex.: \"g_8_A == 60\"); repetível")
    ap.add_argument("--com-virgula", action="store_true", help="NÃO normaliza (id , expr) no arquivo do ESBMC (comportamento antigo; reproduz o defeito)")
    ap.add_argument("--sem-volatile", action="store_true", help="diagnóstico: remove 'volatile' do arquivo do ESBMC")
    ap.add_argument("--rotulo", default="", help="sufixo dos arquivos de saída (permite comparar variantes lado a lado)")
    ap.add_argument("--grep", default="", help="regex: imprime do contraexemplo as linhas que casam (ex.: g_8)")
    a = ap.parse_args()
    if a.dados.suffix == ".parquet":
        import pyarrow.parquet as pq
        rows = {r["pair_id"]: r for r in pq.read_table(a.dados).to_pylist()}
    else:
        import json
        rows = {r["pair_id"]: r for r in (json.loads(x) for x in a.dados.read_text().splitlines() if x.strip())}
    a.workdir.mkdir(parents=True, exist_ok=True)
    inc = [f"-I{a.rt}", f"-I{a.gen}"]
    print(f"{'pair':>5} {'rótulo':<15}{'nativo':<30}{'esbmc':<34}{'tempo':>7}  globais")
    for pid in [int(x) for x in a.pairs.split(",")]:
        r = rows[pid]
        lab = "equivalent" if r["truth_label"] else "not_equivalent"
        src, common, skipped = build(r["program_1_code"], r["program_2_code"], dump=[x for x in a.dump.split(",") if x])
        f = a.workdir / f"miter_{pid}.c"
        f.write_text(src, encoding="utf-8")
        nat, esb, dt, ptrg = "-", "-", "", set()
        if a.native or a.esbmc:                  # a execução nativa também descobre as globais com ponteiro
            cp = subprocess.run(["clang", "-w", "-O0", *inc, "-o", str(f.with_suffix("")), str(f), "-lm"], capture_output=True, text=True)
            if cp.returncode:
                nat = "ERRO compil."
                print(cp.stderr[-300:], file=sys.stderr)
            else:
                try:
                    rp = subprocess.run([str(f.with_suffix(""))], capture_output=True, text=True, timeout=30)
                    ptrg = {x.split()[1] for x in rp.stdout.splitlines() if x.startswith("PTRG")}
                    difs = [x.split()[1] for x in rp.stdout.splitlines() if x.startswith("DIFF")]
                    nat = "igual" if "MITER igual" in rp.stdout else "DIFERENTE: " + ",".join(difs)[:30]
                    for x in rp.stdout.splitlines():
                        if x.startswith("DUMP"):
                            print(f"par {pid} nativo: {x}", file=sys.stderr)
                except subprocess.TimeoutExpired:
                    nat = "timeout"
        if a.esbmc:
            src, common, skipped = build(r["program_1_code"], r["program_2_code"], skip=ptrg, checks=a.checks, inc=inc, campo=not a.sem_campo,
                                         sem_volatile=a.sem_volatile, asserts=a.asserts, virgula=not a.com_virgula)
            f = a.workdir / f"miter_{pid}_esbmc{a.rotulo}.c"
            f.write_text(src, encoding="utf-8")
        if a.esbmc:
            if not shutil.which("esbmc"):
                esb = "esbmc ausente"
            else:
                t0 = time.time()
                try:
                    cp = subprocess.run(["esbmc", "-D__EQB_VERIF__", *inc, *a.flags.split(), str(f), "--unwind", str(a.unwind), "--timeout", f"{a.timeout}s"],
                                        capture_output=True, text=True, timeout=a.timeout + 30)
                    out = cp.stdout + cp.stderr
                    (a.workdir / f"esbmc_{pid}{a.rotulo}.log").write_text(out, encoding="utf-8")
                    falhas = re.findall(r"FAILED\s+\[[^\]]+\]\s+line\s+\d+\s+(\S+)", out)
                    if falhas:
                        print(f"par {pid}{a.rotulo}: asserções FALHAS: {', '.join(falhas)}", file=sys.stderr)
                    if a.grep and "VERIFICATION FAILED" in out:
                        rx = re.compile(a.grep)
                        ls = [l.rstrip() for l in out.splitlines() if rx.search(l)]
                        print(f"par {pid}{a.rotulo}: {len(ls)} linhas do contraexemplo casam {a.grep!r} (primeiras 30):", file=sys.stderr)
                        print("\n".join("  " + l for l in ls[:30]), file=sys.stderr)
                    if "VERIFICATION SUCCESSFUL" in out:
                        esb = f"SUCCESSFUL (k={a.unwind})"
                    elif "VERIFICATION FAILED" in out:
                        m = re.search(r"Violated property:\s*\n\s*file [^\n]*\n\s*([^\n]+)", out)
                        esb = "FAILED " + (m.group(1).strip()[:24] if m else "")
                        if a.detalhe:
                            k = out.find("Violated property")
                            print(f"--- par {pid}: " + out[k:k + 420].strip(), file=sys.stderr)
                    elif "Timed out" in out or "timeout" in out.lower():
                        esb = "timeout"
                    else:
                        esb = "ERRO: " + out.strip().splitlines()[-1][:24] if out.strip() else "ERRO"
                except subprocess.TimeoutExpired:
                    esb = "timeout"
                dt = f"{time.time() - t0:.1f}s"
        print(f"{pid:>5} {lab:<15}{nat:<30}{esb:<34}{dt:>7}  comp={len(common)} ign={len(skipped)} ptr={len(ptrg)}")


if __name__ == "__main__":
    main()
