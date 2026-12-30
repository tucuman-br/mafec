"""Estágio de DIVERGÊNCIA do lote EquiBench/MAFEC: certificado de que um programa C inteiro não termina.

Contexto: programas Csmith com laço infinito (goto para trás ou for vazio) estouram o --unwind do ESBMC e caíam em
`not_proven`. Laço infinito é comportamento DEFINIDO em C (não é UB); o programa tem o estado `diverge` e observável ⊥.

Certificado para um laço com rótulo L e pré-condição φ (init + step + gate), tudo checado com z3 E bitwuzla:
  init  φ vale na primeira chegada a L a partir do início do programa (BMC)
  step  com os globais modificados sorteados (havoc) e φ assumida, UMA passada a partir de L volta a L com φ,
        sem sair da função e sem UB de overflow/shift
  gate  execução nativa (UBSan+ASan): φ vale nas N primeiras chegadas a L (cobertura empírica, não prova)
init + step => o programa nunca sai do laço. Qualquer obrigação que falhe NÃO refuta nada: o par segue `not_proven`.
Vacuidade: o step só vale se o estado "φ assumida" for ALCANÇÁVEL (senão o assume(φ) torna o passo vazio). Uma 4ª
consulta confirma isso (esperado: FAILED[vacuo], ou seja, o ponto é alcançável). Como o ESBMC 8.6.0 liga as asserções de
desenrolamento por padrão, um laço interno que excede --unwind falha o step em vez de passar em silêncio.

Limitações conhecidas (ver docs): ponteiros globais não entram no havoc (o step parte do valor inicial deles; cada
caso confere que não são reatribuídos na região); o gate é empírico; a φ é fornecida por par (tabela CSV) e nunca
é inferida aqui. φ errada só produz `nao_validado`, nunca um certificado falso.
"""
from __future__ import annotations

import csv
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

PRE_NATIVO = "#include <stdio.h>\n#include <unistd.h>\n"
FLAGS = ["--no-bounds-check", "--no-pointer-check", "--no-div-by-zero-check",
         "--overflow-check", "--ub-shift-check", "-D__EQB_VERIF__"]
INT = r"(?:u?int(?:8|16|32|64)_t|int|unsigned(?:\s+int)?|long(?:\s+long)?|short|char)"
CAMPOS_TABELA = ["pair", "lado", "funcao", "rotulo", "ancora", "callargs", "phi", "havoc", "unwind", "sub_pat", "sub_rep"]


@dataclass
class Spec:
    pair: int
    lado: str
    funcao: str = "func_1"
    rotulo: str = ""
    ancora: str = ""
    callargs: str = ""
    phi: str = ""
    havoc: str = ""
    unwind: int = 50
    subs: list[tuple[str, str]] = field(default_factory=list)
    estrito: bool = False          # modo estrito: sorteia parâmetros e locais inteiros e fixa ponteiros-parâmetro (ver endurecer)

    @property
    def pendente(self) -> bool:
        return any(x.strip() in ("", "?") for x in (self.funcao, self.rotulo, self.phi))


def carregar_tabela(path: Path | str) -> dict[tuple[int, str], Spec]:
    """CSV (colunas CAMPOS_TABELA) -> {(pair, lado): Spec}. Campos '?' ou vazios em funcao/rotulo/phi = pendente."""
    tab: dict[tuple[int, str], Spec] = {}
    with open(path, newline="", encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            if not (r.get("pair") or "").strip():
                continue
            s = Spec(pair=int(r["pair"]), lado=r["lado"].strip().upper(), funcao=r["funcao"].strip(),
                     rotulo=r["rotulo"].strip(), ancora=r["ancora"], callargs=r["callargs"], phi=r["phi"].strip(),
                     havoc=r["havoc"].strip(), unwind=int(r["unwind"] or 50))
            if (r.get("sub_pat") or "").strip():
                s.subs.append((r["sub_pat"], r["sub_rep"]))
            tab[(s.pair, s.lado)] = s
    return tab


# ---------------------------------------------------------------- havoc

def tipo_nondet(t: str) -> str:
    t = t.replace("volatile", "").strip()
    uns = t.startswith("uint") or t.startswith("unsigned") or t in ("size_t", "_Bool")
    return "nondet_ulong" if uns else "nondet_long"


def parse_havoc(s: str) -> list[tuple[str, str]]:
    out = []
    for item in [x for x in (s or "").split(",") if x.strip()]:
        lv, t = item.rsplit(":", 1)
        out.append((lv.strip(), t.strip()))
    return out


def havoc_stmt(lv: str, t: str) -> str:
    if lv.endswith("^"):                      # agregado (struct/union): sorteia os BYTES do objeto inteiro (qualquer valor possível)
        n = lv[:-1]
        return ("{ unsigned char *__hb = (unsigned char *)&%s; unsigned long __hi; "
                "for (__hi = 0; __hi < sizeof(%s); __hi++) __hb[__hi] = (unsigned char)nondet_ulong(); }\n" % (n, n))
    nd = tipo_nondet(t)
    if "#" in lv:
        nome, dims_s = lv.split("#")
        dims = [int(x) for x in dims_s.split("x")]
        idx = "".join("[__h%d]" % k for k in range(len(dims)))
        loops = "".join("for (__h%d = 0; __h%d < %d; __h%d++) " % (k, k, d, k) for k, d in enumerate(dims))
        decl = "{ int " + ", ".join("__h%d" % k for k in range(len(dims))) + "; " + loops
        return "%s%s%s = (%s)%s(); }\n" % (decl, nome, idx, t, nd)
    return "%s = (%s)%s();\n" % (lv, t, nd)


def havoc_auto(src: str) -> tuple[str, list[str]]:
    """Globais inteiros (escalares e vetores) usados entre a definição de func_1 e main. (lista --havoc, ignorados).
    Pula ponteiros, structs/unions e const (o certificado não os sorteia: ver limitações)."""
    L = src.split("\n")
    ini = [i for i, ln in enumerate(L, 1) if re.match(r"static.*func_1\(void\)", ln)]
    fim = [i for i, ln in enumerate(L, 1) if ln.startswith("int main")]
    if not ini or not fim:
        return "", ["func_1 ou main não encontradas"]
    toks: set[str] = set()
    for ln in L[ini[-1] - 1:fim[0]]:
        toks |= set(re.findall(r"\bg_\d+\b", ln))
    out, skip = [], []
    for g in sorted(toks, key=lambda x: int(x[2:])):
        m = None
        for ln in L:
            m = re.match(r"\s*static\s+(?P<q>(?:volatile\s+|const\s+)*)(?P<t>[A-Za-z_][\w ]*?)\s+"
                         r"(?P<ptr>\*?\s*(?:volatile\s*)?)%s(?P<dims>(?:\[\d+\])*)\s*(?:=|;)" % g, ln)
            if m:
                break
        if not m:
            skip.append(g + " (sem declaracao encontrada)")
            continue
        t, q = m.group("t").strip(), m.group("q")
        if m.group("ptr").strip() or "const" in q or not re.fullmatch(INT, t):
            skip.append("%s (%s%s%s)" % (g, q, t, " *" if m.group("ptr").strip() else ""))
            continue
        dims = re.findall(r"\[(\d+)\]", m.group("dims"))
        out.append("%s#%s:%s" % (g, "x".join(dims), t) if dims else "%s:%s" % (g, t))
    return ",".join(out), skip


def expandir_havoc(spec_havoc: str, src: str) -> str:
    partes = []
    for tok in spec_havoc.split(","):
        tok = tok.strip()
        if tok == "@auto":
            h, _ = havoc_auto(src)
            if h:
                partes.append(h)
        elif tok:
            partes.append(tok)
    return ",".join(partes)


# ---------------------------------------------------------------- geração dos harness

def achar_corpo(src: str, nome: str) -> int:
    m = re.search(r"(?m)^[A-Za-z_][^;{}=]*?\b%s\s*\([^;{}]*\)\s*\{" % re.escape(nome), src)
    if not m:
        raise ValueError("função %s não encontrada (definição)" % nome)
    return m.end()


def rotulo_auto(src: str, funcao: str) -> str:
    """Rótulo-alvo de `goto` dentro de `funcao`, quando é único (senão ValueError: o par fica sem certificado)."""
    i = achar_corpo(src, funcao)
    depth, j = 1, i
    while j < len(src) and depth:
        depth += {"{": 1, "}": -1}.get(src[j], 0)
        j += 1
    corpo = src[i:j]
    cand = sorted({m for m in re.findall(r"\bgoto\s+(\w+)\s*;", corpo)
                   if re.search(r"(?m)^\s*%s\s*:(?!:)" % re.escape(m), corpo)})
    if len(cand) != 1:
        raise ValueError("rótulo automático ambíguo ou ausente em %s: %s" % (funcao, cand))
    return cand[0]


def insere_main(src: str, texto: str) -> str:
    m = re.search(r"(?m)^int\s+main\s*\([^)]*\)\s*\{", src)
    if not m:
        raise ValueError("main não encontrada")
    return src[:m.end()] + "\n" + texto + "\n" + src[m.end():]


def subst_label(src: str, label: str, novo: str) -> str:
    pat = re.compile(r"(?m)^(\s*)%s\s*:(?!:)" % re.escape(label))
    if len(pat.findall(src)) != 1:
        raise ValueError("rótulo %s: esperado exatamente 1 ocorrência" % label)
    return pat.sub(lambda m: m.group(1) + label + ": " + novo, src)


def aplica_subs(src: str, subs: list[tuple[str, str]]) -> str:
    for pat, rep in subs:
        src, n = re.subn(pat, rep.replace("\\n", "\n"), src, flags=re.S)
        if n != 1:
            raise ValueError("sub: esperado exatamente 1 ocorrência, achei %d" % n)
    return src


ND = ("extern long nondet_long(void);\nextern unsigned long nondet_ulong(void);\n"
      "extern void __ESBMC_assert(_Bool, const char*);\nextern void __ESBMC_assume(_Bool);\n")


def gera(src: str, modo: str, spec: Spec, havoc: str, gate_n: int = 1_000_000, vac: bool = False) -> str:
    phi = "(%s)" % spec.phi
    if modo == "init":
        return ND + subst_label(src, spec.rotulo, '{ __ESBMC_assert(%s,"init"); __ESBMC_assume(0); }' % phi)
    if modo == "step":
        hv = "".join(havoc_stmt(lv, t) for lv, t in parse_havoc(havoc))
        s = src
        i = achar_corpo(s, spec.funcao)
        if spec.ancora:
            mm = re.search(spec.ancora, s[i:])
            if not mm:
                raise ValueError("âncora não encontrada dentro de %s" % spec.funcao)
            i = s.rfind("\n", 0, i + mm.start()) + 1
        fim = '__ESBMC_assert(0,"vacuo"); }' if vac else "goto %s; }" % spec.rotulo
        pro = ("\n static int __cert_on = 1;\n if (__cert_on) { __cert_on = 0;\n" + hv +
               " __ESBMC_assume(%s);\n %s\n" % (phi, fim))
        s = s[:i] + pro + s[i:]
        s = re.sub(r"\bgoto\s+%s\s*;(?![^\n]*__cert_on)" % re.escape(spec.rotulo),
                   '{ __ESBMC_assert(%s,"step"); __ESBMC_assume(0); }' % phi, s)
        s = s.replace('__ESBMC_assume(%s);\n { __ESBMC_assert(%s,"step"); __ESBMC_assume(0); } }' % (phi, phi),
                      '__ESBMC_assume(%s);\n %s' % (phi, fim))
        s = insere_main(s, "%s(%s);\n __ESBMC_assert(0,\"saida: fn retornou\"); __ESBMC_assume(0);" % (spec.funcao, spec.callargs))
        return ND + s
    if modo == "gate":
        chk = ('{ static unsigned long __n; if (!%s) { fprintf(stderr,"PHI_VIOLADO\\n"); _exit(3); } '
               'if (++__n == %dUL) { fprintf(stderr,"GATE_OK\\n"); _exit(0); } }' % (phi, gate_n))
        return PRE_NATIVO + subst_label(src, spec.rotulo, chk)
    raise ValueError("modo inválido: " + modo)


# ---------------------------------------------------------------- modo estrito

def _split_top(txt: str) -> list[str]:
    """Divide por vírgulas de nível 0 (parênteses, colchetes e chaves)."""
    out, depth, cur = [], 0, ""
    for ch in txt:
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        if ch == "," and depth == 0:
            out.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        out.append(cur.strip())
    return out


def parse_params(src: str, funcao: str) -> list[dict]:
    """Parâmetros de `funcao`: [{nome, tipo, ptr, agregado}]. (void) e () dão lista vazia."""
    m = re.search(r"(?m)^[A-Za-z_][^;{}=]*?\b%s\s*\(([^;{}]*)\)\s*\{" % re.escape(funcao), src)
    if not m:
        raise ValueError("função %s não encontrada (definição)" % funcao)
    txt = re.sub(r"\s+", " ", m.group(1)).strip()
    if txt in ("", "void"):
        return []
    ps = []
    for item in _split_top(txt):
        mm = re.match(r"^(?P<t>.*?)(?P<n>[A-Za-z_]\w*)\s*(?P<d>(?:\[[^\]]*\])*)$", item)
        if not mm:
            raise ValueError("parâmetro não reconhecido: %r" % item)
        t = mm.group("t").strip()
        ptr = "*" in t or bool(mm.group("d"))
        ps.append(dict(nome=mm.group("n"), tipo=t.replace("*", "").strip(), ptr=ptr,
                       agregado=(not ptr) and not re.fullmatch(INT, t)))
    return ps


def callargs_padrao(params: list[dict]) -> list[str]:
    out = []
    for p in params:
        out.append("(%s){0}" % p["tipo"] if p["agregado"] else "0")
    return out


def locais_antes(src: str, funcao: str, rotulo: str) -> list[str]:
    """Itens de --havoc para locais INTEIROS (escalares e vetores) declarados em `funcao` antes do rótulo E ainda em escopo
    nele: declarações de blocos `{ }` já fechados antes do rótulo são ignoradas (o nome não existe no rótulo)."""
    i = achar_corpo(src, funcao)
    m = re.search(r"(?m)^\s*%s\s*:(?!:)" % re.escape(rotulo), src[i:])
    if not m:
        raise ValueError("rótulo %s não está em %s" % (rotulo, funcao))
    corpo = src[i:i + m.start()]
    pilha, prox, decls = [0], 1, []
    for ln in corpo.split("\n"):
        mm = re.match(r"^\s*(?P<t>%s)\s+(?P<n>[A-Za-z_]\w*)(?P<d>(?:\[\d+\])*)\s*(?:=|;|,)" % INT, ln)
        if mm:
            t, n = mm.group("t").strip(), mm.group("n")
            dims = re.findall(r"\[(\d+)\]", mm.group("d"))
            decls.append((pilha[-1], "%s#%s:%s" % (n, "x".join(dims), t) if dims else "%s:%s" % (n, t)))
            mc = re.match(r"^\s*%s\s+[A-Za-z_]\w*\s*,\s*([A-Za-z_]\w*)\s*;" % INT, ln)   # `int i, j;`
            if mc:
                decls.append((pilha[-1], "%s:%s" % (mc.group(1), t)))
        for ch in ln:
            if ch == "{":
                pilha.append(prox)
                prox += 1
            elif ch == "}" and len(pilha) > 1:
                pilha.pop()
    abertos = set(pilha)
    return [it for blk, it in decls if blk in abertos]


def endurecer(src: str, spec: Spec, havoc: str) -> tuple[Spec, str]:
    """Modo estrito: o step passa a cobrir TODOS os valores possíveis dos parâmetros e dos locais inteiros.
      - parâmetros inteiros e locais inteiros (antes do rótulo) entram no havoc: φ tem de citar o que o laço usa
        (o init confere φ na chegada real, então nada fica sem verificação);
      - parâmetros ponteiro ganham o conjunto `p == <arg do callargs>` em φ (init confere o valor real da chamada);
      - parâmetro agregado (struct/union por valor) citado depois do rótulo: sorteado BYTE A BYTE (item `nome^:tipo`),
        então o passo vale para qualquer valor dele (superconjunto do real; falha por UB em valor absurdo só deixa de provar).
    Devolve (spec com φ e callargs completos, lista --havoc final)."""
    params = parse_params(src, spec.funcao)
    args = _split_top(spec.callargs) if spec.callargs.strip() else callargs_padrao(params)
    if len(args) != len(params):
        raise ValueError("callargs tem %d argumentos e %s tem %d parâmetros" % (len(args), spec.funcao, len(params)))
    i = achar_corpo(src, spec.funcao)
    m = re.search(r"(?m)^\s*%s\s*:(?!:)" % re.escape(spec.rotulo), src[i:])
    if not m:
        raise ValueError("rótulo %s não está em %s" % (spec.rotulo, spec.funcao))
    depois = src[i + m.start():]
    itens = [x.strip() for x in havoc.split(",") if x.strip()]
    ja = {x.rsplit(":", 1)[0].split("#")[0] for x in itens}
    conj = []
    for p, a in zip(params, args):
        if p["agregado"]:
            if re.search(r"\b%s\b" % re.escape(p["nome"]), depois) and p["nome"] not in ja:
                itens.append("%s^:%s" % (p["nome"], p["tipo"]))
                ja.add(p["nome"])
        elif p["ptr"]:
            conj.append("%s == (%s)" % (p["nome"], a))
        elif p["nome"] not in ja:
            itens.append("%s:%s" % (p["nome"], p["tipo"]))
            ja.add(p["nome"])
    for it in locais_antes(src, spec.funcao, spec.rotulo):
        nome = it.rsplit(":", 1)[0].split("#")[0]
        if nome not in ja:
            itens.append(it)
            ja.add(nome)
    phi = spec.phi if not conj else "(%s) && %s" % (spec.phi, " && ".join(conj))
    return replace(spec, phi=phi, callargs=",".join(args)), ",".join(itens)


# ---------------------------------------------------------------- execução

def esbmc_cert(arq: Path, unwind: int, inc: list[str], solver: str, timeout: int) -> str:
    """SUCCESSFUL | FAILED[<asserção>] | TIMEOUT | UNKNOWN | SEM_ESBMC."""
    exe = shutil.which("esbmc")
    if not exe:
        return "SEM_ESBMC"
    cmd = [exe, str(arq), "--unwind", str(unwind), *FLAGS, *inc, "--bitwuzla" if solver == "bitwuzla" else "--z3"]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return "TIMEOUT"
    o = p.stdout + p.stderr
    if "VERIFICATION SUCCESSFUL" in o:
        return "SUCCESSFUL"
    if "VERIFICATION FAILED" in o:
        mm = re.findall(r"^\s*(alcancavel|init|step|vacuo|saida: fn retornou)\s*$", o, re.M)
        return "FAILED[%s]" % (mm[0] if mm else "?")
    return "UNKNOWN"


def gate_nativo(arq: Path, inc: list[str], timeout: int, san: bool = True) -> str:
    """GATE_OK | PHI_VIOLADO | SAIU(rc=N) | GATE_TIMEOUT | SANITIZER: ... | COMPILA_ERRO: ..."""
    exe = shutil.which("clang") or shutil.which("gcc")
    if not exe:
        return "COMPILA_ERRO: sem compilador"
    b = str(arq) + ".bin"
    sanf = ["-fsanitize=undefined,address", "-fno-sanitize-recover=all"] if san else []
    r = subprocess.run([exe, "-w", "-O0", *sanf, *inc, str(arq), "-o", b, "-lm"], capture_output=True, text=True)
    if r.returncode:
        return "COMPILA_ERRO: " + r.stderr[:200]
    try:
        p = subprocess.run([b], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return "GATE_TIMEOUT(sem chegar a N)"
    if "GATE_OK" in p.stderr:
        return "GATE_OK"
    if "PHI_VIOLADO" in p.stderr:
        return "PHI_VIOLADO"
    if "runtime error" in p.stderr or "AddressSanitizer" in p.stderr:
        return "SANITIZER: " + p.stderr.strip().splitlines()[0][:160]
    return "SAIU(rc=%d)" % p.returncode


def compila_sintaxe(arq: Path, inc: list[str]) -> str:
    """'' se o harness compila (clang -fsyntax-only); senão o início do erro."""
    exe = shutil.which("clang") or shutil.which("gcc")
    if not exe:
        return ""
    r = subprocess.run([exe, "-fsyntax-only", "-w", *inc, str(arq)], capture_output=True, text=True)
    return "" if r.returncode == 0 else r.stderr.strip()[:300]


def certificar(arq: Path, spec: Spec, inc: list[str], outdir: Path, timeout: int = 900,
               gate_n: int = 1_000_000, gate_t: int = 180, gate_san: bool = True,
               gate_antes: bool = False, validador=None, validador_ativo: bool = False) -> dict:
    """Roda init, step e vacuidade (ESBMC) e o gate nativo. estado: diverge | nao_validado | sem_parametros.
    init e step valem nos DOIS solucionadores; a vacuidade (z3) tem de dar FAILED[vacuo] (o estado φ é alcançável).
    gate_antes=True: compila os harness e roda o gate nativo ANTES do ESBMC (propostas de LLM: barato primeiro).
    Para na primeira obrigação que falhar (o que sobra do certificado não muda o resultado)."""
    t0 = time.time()
    res = {"estado": "nao_validado", "detalhe": "", "tempo_s": 0.0}
    try:
        if spec.pendente:
            res.update(estado="sem_parametros", detalhe="tabela sem função/rótulo/φ para este programa")
            return res
        outdir.mkdir(parents=True, exist_ok=True)
        src = aplica_subs(Path(arq).read_text(encoding="utf-8"), spec.subs)
        if spec.rotulo == "@goto":
            spec = replace(spec, rotulo=rotulo_auto(src, spec.funcao))
        havoc = expandir_havoc(spec.havoc, src)
        if spec.estrito:
            spec, havoc = endurecer(src, spec, havoc)
        arqs = {}
        for modo in ("init", "step", "vac", "gate"):
            arqs[modo] = outdir / f"{Path(arq).stem}_{modo}.c"
            arqs[modo].write_text(gera(src, "step" if modo == "vac" else modo, spec, havoc, gate_n, vac=(modo == "vac")),
                                  encoding="utf-8")

        def gate_nat() -> bool:
            g = gate_nativo(arqs["gate"], inc, gate_t, gate_san)
            res["gate"] = g
            if g != "GATE_OK":
                res["detalhe"] = f"gate: {g}"
                return False
            return True

        if gate_antes:
            for modo in ("init", "step"):
                err = compila_sintaxe(arqs[modo], inc)
                if err:
                    res["detalhe"] = f"compilacao {modo}: {err}"
                    return res
            if validador is not None:                      # portao GV: validador interno de φ (entre G1 e G2)
                v = validador(src, spec, inc, outdir)
                res["validador"] = v.get("veredito", "")
                res["validador_motivo"] = v.get("motivo", "")
                res["validador_t"] = v.get("tempo", 0)
                if validador_ativo and v.get("veredito") == "INVALIDA":
                    c = v.get("contra") or ""
                    res["detalhe"] = "validador: " + v.get("motivo", "") + ("; estado que viola: " + c if c else "")
                    return res
            if not gate_nat():
                return res
        for modo in ("init", "step"):
            for solver in ("z3", "bitwuzla"):
                r = esbmc_cert(arqs[modo], spec.unwind, inc, solver, timeout)
                res[f"{modo}_{solver}"] = r
                if r != "SUCCESSFUL":
                    res["detalhe"] = f"{modo} {solver}: {r}"
                    return res
        r = esbmc_cert(arqs["vac"], spec.unwind, inc, "z3", timeout)
        res["vac"] = r
        if r != "FAILED[vacuo]":
            res["detalhe"] = f"vacuidade z3: {r} (esperado FAILED[vacuo]: φ assumida tem de ser alcançável)"
            return res
        if not gate_antes and not gate_nat():
            return res
        res.update(estado="diverge", detalhe="init+step (z3 e bitwuzla), vacuidade e gate nativo")
        return res
    except Exception as e:                                   # nunca derruba o lote: o par fica sem certificado
        res["detalhe"] = f"erro: {e}"
        return res
    finally:
        res["tempo_s"] = round(time.time() - t0, 1)


# ---------------------------------------------------------------- relatório

def contar_chamadas_llm(raiz: Path) -> int | None:
    """Linhas de var/llm/calls.jsonl (uma por chamada do cliente LLM do MAFEC); None se o arquivo não existe."""
    f = Path(raiz) / "var" / "llm" / "calls.jsonl"
    if not f.exists():
        return None
    with f.open(encoding="utf-8", errors="replace") as fh:
        return sum(1 for ln in fh if ln.strip())
