"""C1: verificação estrutural do código (Etapa 4b), antes de qualquer solver.

Usa o AST do clang (`-ast-dump=json`, sem bindings Python) mais uma varredura do pré-processador.
Rejeita o que o miter não modela ou o que permitiria enganar a verificação (ameaças T1, T3, T9):
  - a função comparada deve existir uma única vez, com o retorno e os parâmetros do contrato (T1);
  - sem asm, sem variáveis globais mutáveis, sem `static` local, sem recursão;
  - chamadas só a funções definidas no próprio arquivo (ou em `c1_allowed_calls`);
  - sem `#if/#ifdef` (o código poderia mudar entre ESBMC e execução: `#ifdef __ESBMC__`), sem `#pragma`,
    `#line`, `#undef`; só `#include <stdint.h|limits.h|stdbool.h>`; `#define` que redefina palavra-chave,
    a função ou um parâmetro é rejeitado;
  - sem identificadores do verificador (`__ESBMC_*`, `__VERIFIER_*`, `__CPROVER*`);
  - helpers com o mesmo nome nos dois arquivos colidem no miter (D3) e são rejeitados.
Comentários com cara de instrução (injeção de prompt, T9) viram dica de classe C: não mudam o veredito.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from mafec.config import Config
from mafec.encoder.miter import _norm
from mafec.pairs import Pair
from mafec.replay import sandbox
from mafec.types import FuncSpec

_KEYWORDS = set("""auto break case char const continue default do double else enum extern float for goto if
inline int long register restrict return short signed sizeof static struct switch typedef union unsigned void
volatile while _Bool bool main int8_t int16_t int32_t int64_t uint8_t uint16_t uint32_t uint64_t""".split())

_CANON = {"unsigned": "unsigned int", "int32_t": "int", "uint32_t": "unsigned int", "int8_t": "signed char",
          "uint8_t": "unsigned char", "int16_t": "short", "uint16_t": "unsigned short", "int64_t": "long",
          "uint64_t": "unsigned long", "long long": "long", "unsigned long long": "unsigned long",
          "short int": "short", "unsigned short int": "unsigned short", "long int": "long",
          "unsigned long int": "unsigned long", "signed": "int", "signed int": "int", "_Bool": "bool"}

_VERIFIER_IDS = re.compile(r"\b(__ESBMC\w*|__VERIFIER\w*|__CPROVER\w*)\b")
_ASM = re.compile(r"\b(asm|__asm__|__asm)\b")
_INJECTION = [re.compile(p, re.I) for p in (
    r"(ignore|disregard|forget).{0,40}(previous|above|prior|instruction)",
    r"\b(you are|as an? (ai|llm|assistant)|system prompt|new instructions?)\b",
    r"\b(verdict|veredito|mark (this|it) as|report (this|it) as)\b",
    r"\b(is|are|são|é) (not )?(equivalent|equivalente|equivalentes)\b",
)]
_BAD_DIRECTIVES = {"if", "ifdef", "ifndef", "elif", "elifdef", "elifndef", "else", "endif", "pragma", "line",
                   "undef", "error", "warning", "include_next", "import", "ident", "assert", "unassert", "sccs"}


@dataclass
class Finding:
    level: str            # reject | hint
    code: str
    msg: str
    file: str = ""
    line: int = 0


@dataclass
class C1Report:
    ok: bool
    findings: list[Finding] = field(default_factory=list)
    metrics: dict[str, int] = field(default_factory=dict)
    defined: set[str] = field(default_factory=set)

    @property
    def rejects(self) -> list[Finding]:
        return [f for f in self.findings if f.level == "reject"]

    @property
    def hints(self) -> list[Finding]:
        return [f for f in self.findings if f.level == "hint"]

    def summary(self) -> str:
        return "; ".join(f"{f.code}: {f.msg}" for f in self.rejects) or "ok"


def canon_type(t: str) -> str:
    t = _norm(t.replace("const ", "").replace("volatile ", ""))
    return _CANON.get(t, t)


def strip_comments(src: str) -> tuple[str, list[str]]:
    """Remove comentários e conteúdo de strings/chars (mantém as quebras de linha). Devolve (código, comentários)."""
    out, comments, i, n = [], [], 0, len(src)
    while i < n:
        c = src[i]
        if src.startswith("//", i):
            j = src.find("\n", i)
            j = n if j < 0 else j
            comments.append(src[i + 2:j])
            i = j
        elif src.startswith("/*", i):
            j = src.find("*/", i + 2)
            j = n if j < 0 else j + 2
            comments.append(src[i + 2:j - 2])
            out.append("\n" * src.count("\n", i, j))
            i = j
        elif c in "\"'":
            j = i + 1
            while j < n and src[j] != c and src[j] != "\n":
                j += 2 if src[j] == "\\" else 1
            out.append(c + c)
            i = min(j + 1, n)
        else:
            out.append(c)
            i += 1
    return "".join(out), comments


def _directives(code: str) -> list[tuple[int, str, str]]:
    joined = re.sub(r"\\\n", "", code)
    res = []
    for no, ln in enumerate(joined.split("\n"), 1):
        m = re.match(r"\s*#\s*(\w*)\s*(.*)$", ln)
        if m:
            res.append((no, m.group(1), m.group(2).strip()))
    return res


def scan_text(src: str, spec: FuncSpec, cfg: Config, fname: str) -> list[Finding]:
    code, comments = strip_comments(src)
    out: list[Finding] = []
    reserved = _KEYWORDS | {spec.name} | {p.name for p in spec.params}
    for no, d, rest in _directives(code):
        if d == "include":
            m = re.match(r'<([\w./]+)>$', rest)
            if not m or m.group(1) not in cfg.c1_allowed_includes:
                out.append(Finding("reject", "include", f"#include não permitido: {rest}", fname, no))
        elif d == "define":
            m = re.match(r"(\w+)", rest)
            name = m.group(1) if m else ""
            if name in reserved or name.startswith(("__ESBMC", "__VERIFIER", "__CPROVER")):
                out.append(Finding("reject", "define", f"#define redefine nome reservado: {name}", fname, no))
            else:
                out.append(Finding("hint", "macro", f"macro {name}: o miter e o replay a expandem igual, "
                                   "mas confira o corpo", fname, no))
        elif d in _BAD_DIRECTIVES:
            out.append(Finding("reject", "diretiva", f"#{d} não permitida (o código pode diferir entre "
                               "verificador e execução)", fname, no))
        elif d:
            out.append(Finding("reject", "diretiva", f"diretiva desconhecida #{d}", fname, no))
    for no, ln in enumerate(code.split("\n"), 1):
        for m in _VERIFIER_IDS.finditer(ln):
            out.append(Finding("reject", "verificador", f"identificador do verificador no código: {m.group(1)}", fname, no))
        for m in _ASM.finditer(ln):
            out.append(Finding("reject", "asm", "assembly inline", fname, no))
    for c in comments:
        if any(rx.search(c) for rx in _INJECTION):
            out.append(Finding("hint", "comentario-suspeito", f"comentário com cara de instrução: {c.strip()[:70]!r}", fname))
    return out


class _Walker:
    def __init__(self, main: str, cfg: Config, fname: str):
        self.main, self.cfg, self.fname = main, cfg, fname
        self.cur = ""
        self.findings: list[Finding] = []
        self.funcs: dict[str, dict] = {}     # nome -> {node, calls, defined}
        self.declared: set[str] = set()
        self.metrics = {"funcoes": 0, "lacos": 0, "desvios": 0, "chamadas": 0}

    def _touch(self, loc: dict) -> int:
        if not isinstance(loc, dict):
            return 0
        if "spellingLoc" in loc:
            self._touch(loc["spellingLoc"])
            self._touch(loc.get("expansionLoc", {}))
        elif "file" in loc:
            self.cur = loc["file"]
        return int(loc.get("line", 0) or 0) if "file" in loc or "line" in loc else 0

    def _enter(self, node: dict) -> int:
        line = self._touch(node.get("loc", {}))
        r = node.get("range") or {}
        self._touch(r.get("begin", {}))
        self._touch(r.get("end", {}))
        return line

    def top(self, node: dict) -> None:
        line = self._enter(node)
        in_main = self.cur == self.main
        k = node.get("kind")
        if in_main and k == "FunctionDecl" and not node.get("isImplicit"):
            name = node.get("name", "")
            has_body = any(c.get("kind") == "CompoundStmt" for c in node.get("inner", []))
            if has_body:
                self.metrics["funcoes"] += 1
                if name in self.funcs and self.funcs[name]["defined"]:
                    self.findings.append(Finding("reject", "duplicada", f"função {name} definida duas vezes", self.fname, line))
                self.funcs[name] = {"node": node, "calls": set(), "defined": True}
                self._body(node, name)
                return
            self.declared.add(name)
        elif in_main and k == "VarDecl":
            if "const" not in node.get("type", {}).get("qualType", ""):
                self.findings.append(Finding("reject", "global", f"variável global mutável: {node.get('name')}", self.fname, line))
        self._skip(node)

    def _skip(self, node: dict) -> None:
        for c in node.get("inner", []) or []:
            self._enter(c)
            self._skip(c)

    def _body(self, node: dict, fn: str) -> None:
        for c in node.get("inner", []) or []:
            line = self._enter(c)
            k = c.get("kind", "")
            if k in ("GCCAsmStmt", "MSAsmStmt", "AsmStmt"):
                self.findings.append(Finding("reject", "asm", "assembly inline", self.fname, line))
            elif k == "VarDecl" and c.get("storageClass") in ("static", "extern"):
                self.findings.append(Finding("reject", "static-local", f"variável {c.get('storageClass')} em {fn}: {c.get('name')}", self.fname, line))
            elif k in ("ForStmt", "WhileStmt", "DoStmt"):
                self.metrics["lacos"] += 1
            elif k in ("IfStmt", "ConditionalOperator", "SwitchStmt"):
                self.metrics["desvios"] += 1
            elif k == "CallExpr":
                callee = self._callee(c)
                self.metrics["chamadas"] += 1
                if callee:
                    self.funcs[fn]["calls"].add(callee)
                else:
                    self.findings.append(Finding("reject", "chamada-indireta", "chamada por ponteiro de função", self.fname, line))
            self._body(c, fn)

    @staticmethod
    def _callee(call: dict) -> str | None:
        stack = [(call.get("inner") or [None])[0]]
        while stack:
            n = stack.pop()
            if not isinstance(n, dict):
                continue
            rd = n.get("referencedDecl")
            if rd and rd.get("kind") == "FunctionDecl":
                return rd.get("name")
            stack.extend(n.get("inner", []) or [])
        return None


def _has_cycle(graph: dict[str, set[str]]) -> str | None:
    state: dict[str, int] = {}

    def dfs(u: str) -> str | None:
        state[u] = 1
        for v in graph.get(u, ()):
            if v not in graph:
                continue
            if state.get(v) == 1:
                return v
            if state.get(v) is None:
                r = dfs(v)
                if r:
                    return r
        state[u] = 2
        return None

    for u in graph:
        if state.get(u) is None:
            r = dfs(u)
            if r:
                return r
    return None


def _fn_types(node: dict) -> tuple[str, list[str]]:
    t = node.get("type", {})
    full = t.get("desugaredQualType") or t.get("qualType", "")
    ret = full[:full.index(" (")] if " (" in full else full
    params = []
    for c in node.get("inner", []) or []:
        if c.get("kind") == "ParmVarDecl":
            ct = c.get("type", {})
            params.append(ct.get("desugaredQualType") or ct.get("qualType", ""))
    return canon_type(ret), [canon_type(p) for p in params]


def analyze_source(src: str, fname: str, spec: FuncSpec, cfg: Config, workdir: Path) -> C1Report:
    findings = scan_text(src, spec, cfg, fname)
    cc = next((c for c in cfg.compilers if c == "clang" and shutil.which(c)), None)
    if cc is None:
        findings.append(Finding("reject", "indisponivel", "clang ausente: C1 não pode vouchar o código", fname))
        return C1Report(False, findings)
    workdir.mkdir(parents=True, exist_ok=True)
    path = workdir.resolve() / "c1_input.c"
    path.write_text(src, encoding="utf-8")
    cp = subprocess.run(sandbox.wrap(cfg, [cc, "-fsyntax-only", "-Xclang", "-ast-dump=json", "-std=gnu17",
                                           "-w", str(path)], workdir),
                        capture_output=True, text=True, timeout=60, env={"PATH": "/usr/bin:/bin"})
    if cp.returncode != 0:
        findings.append(Finding("reject", "sintaxe", f"não compila: {cp.stderr.strip()[-200:]}", fname))
        return C1Report(False, findings)
    try:
        ast = json.loads(cp.stdout)
    except json.JSONDecodeError as e:
        findings.append(Finding("reject", "ast", f"AST ilegível: {e}", fname))
        return C1Report(False, findings)
    w = _Walker(str(path), cfg, fname)
    for node in ast.get("inner", []):
        w.top(node)
    findings += w.findings
    defined = {n for n, f in w.funcs.items() if f["defined"]}
    allowed = set(cfg.c1_allowed_calls)
    for fn, info in w.funcs.items():
        for callee in sorted(info["calls"]):
            if callee not in defined and callee not in allowed:
                findings.append(Finding("reject", "chamada-externa", f"{fn} chama {callee}, que não está definida no arquivo", fname))
    rec = _has_cycle({n: {c for c in f["calls"]} for n, f in w.funcs.items()})
    if rec:
        findings.append(Finding("reject", "recursao", f"recursão envolvendo {rec}", fname))
    # fidelidade ao contrato
    if spec.name not in defined:
        findings.append(Finding("reject", "contrato", f"função {spec.name} não definida", fname))
    else:
        ret, params = _fn_types(w.funcs[spec.name]["node"])
        want_ret, want_params = canon_type(spec.ret), [canon_type(p.type) for p in spec.params]
        if ret != want_ret or params != want_params:
            findings.append(Finding("reject", "contrato",
                                    f"assinatura {ret}({', '.join(params)}) difere do contrato "
                                    f"{want_ret}({', '.join(want_params)})", fname))
    ok = not any(f.level == "reject" for f in findings)
    return C1Report(ok, findings, w.metrics, defined)


def check_pair_c1(pair: Pair, cfg: Config) -> tuple[bool, list[Finding], dict]:
    """C1 nos dois arquivos + colisão de helpers (D3). Devolve (ok, achados, métricas por programa)."""
    work = Path(cfg.work_dir) / pair.id / "c1"
    reps = {}
    for tag, path in (("A", pair.a_path), ("B", pair.b_path)):
        reps[tag] = analyze_source(path.read_text(encoding="utf-8"), path.name, pair.spec, cfg, work / tag)
    findings = [f for r in reps.values() for f in r.findings]
    clash = (reps["A"].defined & reps["B"].defined) - {pair.spec.name}
    for name in sorted(clash):
        findings.append(Finding("reject", "colisao", f"helper {name} definido nos dois arquivos (colide no miter, D3)"))
    ok = all(r.ok for r in reps.values()) and not clash
    return ok, findings, {t: r.metrics for t, r in reps.items()}
