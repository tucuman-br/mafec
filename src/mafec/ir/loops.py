"""Decomposição de uma função com UM laço em prefixo, laço e sufixo (Etapa 5).

Forma suportada (qualquer outra é recusada com o motivo, nunca aproximada):
    T f(params) { <prefixo sem laços>  for/while (cond) { corpo }  <sufixo com return> }
O corpo não pode ter break, continue, return, goto, rótulo, switch, laços aninhados, chamadas, `&`, `*`,
vetores ou membros. Os trechos são fatias EXATAS do texto original (por offsets do AST), de modo que a
concatenação reconstrói a função. V = variáveis atribuídas no laço (sintaticamente); o verificador
confere depois, no modelo, que nenhuma outra variável muda (teste de moldura).
"""
from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from mafec.config import Config
from mafec.encoder.miter import MiterError, _nondet, _norm
from mafec.replay import sandbox
from mafec.types import FuncSpec


class LoopUnsupported(Exception):
    pass


_ASSIGN = {"=", "+=", "-=", "*=", "/=", "%=", "<<=", ">>=", "&=", "^=", "|="}
_FORBIDDEN = {"BreakStmt": "break", "ContinueStmt": "continue", "ReturnStmt": "return", "GotoStmt": "goto",
              "LabelStmt": "rótulo", "SwitchStmt": "switch", "ForStmt": "laço aninhado",
              "WhileStmt": "laço aninhado", "DoStmt": "laço aninhado", "CallExpr": "chamada de função",
              "ArraySubscriptExpr": "vetor", "MemberExpr": "membro de struct", "GCCAsmStmt": "asm",
              "StmtExpr": "expressão de bloco", "VAArgExpr": "va_arg"}


@dataclass
class LoopInfo:
    func: str
    ret: str
    params: list[tuple[str, str]]
    scope: list[tuple[str, str]]          # parâmetros + locais declarados antes do laço (e no init do for)
    pro: str                              # prefixo + init do for (comandos, terminam em ';')
    cond: str
    step: str                             # expressão do incremento ('' se não há)
    body: str                             # bloco "{ ... }"
    suffix: str
    modified: list[str]                   # V, na ordem de `scope`
    kind: str                             # for | while
    original: str = ""                    # corpo original, para conferir a reconstrução

    def types(self) -> dict[str, str]:
        return dict(self.scope)


def clang_ast(cfg: Config, src: str, workdir: Path) -> dict:
    if not shutil.which("clang"):
        raise LoopUnsupported("clang ausente")
    workdir.mkdir(parents=True, exist_ok=True)
    path = workdir.resolve() / "loop_input.c"
    path.write_text(src, encoding="utf-8")
    cp = subprocess.run(sandbox.wrap(cfg, ["clang", "-fsyntax-only", "-Xclang", "-ast-dump=json", "-std=gnu17",
                                           "-w", str(path)], workdir),
                        capture_output=True, text=True, timeout=60, env={"PATH": "/usr/bin:/bin"})
    if cp.returncode != 0:
        raise LoopUnsupported(f"não compila: {cp.stderr.strip()[-160:]}")
    return json.loads(cp.stdout)


def _off(loc: dict) -> int:
    if "spellingLoc" in loc or "expansionLoc" in loc:
        raise LoopUnsupported("macro dentro do laço ou do corpo")
    if "offset" not in loc:
        raise LoopUnsupported("AST sem offsets")
    return loc["offset"]


def _span(node: dict) -> tuple[int, int]:
    r = node["range"]
    e = r["end"]
    return _off(r["begin"]), _off(e) + int(e.get("tokLen", 1))


def _walk(node, fn):
    if isinstance(node, dict):
        fn(node)
        for c in node.get("inner", []) or []:
            _walk(c, fn)


def _has_loop(node: dict) -> bool:
    found = []
    _walk(node, lambda n: found.append(n.get("kind")) if n.get("kind") in ("ForStmt", "WhileStmt", "DoStmt") else None)
    return bool(found)


def _vtype(n: dict) -> str:
    return _norm(n.get("type", {}).get("qualType", ""))


def _decls(stmt: dict) -> list[tuple[str, str]]:
    out = []
    for c in stmt.get("inner", []) or []:
        if c.get("kind") == "VarDecl":
            if c.get("storageClass") in ("static", "extern"):
                raise LoopUnsupported(f"variável {c.get('storageClass')}: {c.get('name')}")
            out.append((c["name"], _vtype(c)))
    return out


def decompose(src: str, spec: FuncSpec, cfg: Config, workdir: Path) -> LoopInfo:
    ast = clang_ast(cfg, src, workdir)
    fns = [n for n in ast.get("inner", []) if n.get("kind") == "FunctionDecl" and n.get("name") == spec.name
           and any(c.get("kind") == "CompoundStmt" for c in n.get("inner", []))]
    if len(fns) != 1:
        raise LoopUnsupported(f"função {spec.name} não encontrada ou duplicada")
    fn = fns[0]
    body = next(c for c in fn["inner"] if c.get("kind") == "CompoundStmt")
    stmts = body.get("inner", []) or []
    b0, b1 = _span(body)
    loops = [i for i, s in enumerate(stmts) if s.get("kind") in ("ForStmt", "WhileStmt", "DoStmt")]
    if len(loops) != 1:
        raise LoopUnsupported(f"esperado 1 laço no nível superior, achei {len(loops)}")
    li = loops[0]
    loop = stmts[li]
    if loop["kind"] == "DoStmt":
        raise LoopUnsupported("do-while não suportado")
    for i, s in enumerate(stmts):
        if i != li and _has_loop(s):
            raise LoopUnsupported("laço aninhado em outro comando")
    after = stmts[li + 1:]
    if not any(s.get("kind") == "ReturnStmt" for s in after):
        raise LoopUnsupported("o sufixo precisa terminar em return")
    pre = stmts[:li]
    for s in pre:
        _walk(s, lambda n: (_ for _ in ()).throw(LoopUnsupported("return antes do laço")) if n.get("kind") == "ReturnStmt" else None)

    def text(a: int, b: int) -> str:
        return src[a:b]

    starts = [_span(s)[0] for s in stmts]
    ends = starts[1:] + [b1 - 1]                         # até a '}' do corpo
    pro = "".join(text(starts[i], ends[i]) for i in range(li))
    suffix = "".join(text(starts[i], ends[i]) for i in range(li + 1, len(stmts)))
    scope = [(p.name, _norm(p.type)) for p in spec.params]
    for s in pre:
        if s.get("kind") == "DeclStmt":
            scope += _decls(s)

    kids = loop.get("inner", []) or []
    if loop["kind"] == "ForStmt":
        init, _cv, cond, inc, lbody = (kids + [{}] * 5)[:5]
        if not cond.get("kind"):
            raise LoopUnsupported("for sem condição")
        if init.get("kind"):
            a, b = _span(init)
            t = text(a, b).rstrip()
            pro += t if t.endswith(";") else t + ";"
            if init.get("kind") == "DeclStmt":
                scope += _decls(init)
        step = text(*_span(inc)) if inc.get("kind") else ""
        kind = "for"
    else:
        cond, lbody = kids[0], kids[1]
        step, kind = "", "while"
    if lbody.get("kind") != "CompoundStmt":
        raise LoopUnsupported("corpo do laço sem chaves")
    cond_t, body_t = text(*_span(cond)), text(*_span(lbody))

    local: set[str] = set()
    mod: set[str] = set()

    def visit(n: dict):
        k = n.get("kind", "")
        if k in _FORBIDDEN:
            raise LoopUnsupported(f"{_FORBIDDEN[k]} no laço")
        if k == "VarDecl":
            if n.get("storageClass") in ("static", "extern"):
                raise LoopUnsupported("variável static/extern no laço")
            local.add(n["name"])
        if k == "UnaryOperator" and n.get("opcode") in ("&", "*"):
            raise LoopUnsupported(f"operador unário {n['opcode']} no laço")
        tgt = None
        if k == "BinaryOperator" and n.get("opcode") in _ASSIGN:
            tgt = (n.get("inner") or [None])[0]
        elif k == "CompoundAssignOperator":
            tgt = (n.get("inner") or [None])[0]
        elif k == "UnaryOperator" and n.get("opcode") in ("++", "--"):
            tgt = (n.get("inner") or [None])[0]
        if tgt is not None:
            while tgt and tgt.get("kind") in ("ParenExpr",):
                tgt = (tgt.get("inner") or [None])[0]
            rd = (tgt or {}).get("referencedDecl")
            if not rd or rd.get("kind") not in ("VarDecl", "ParmVarDecl"):
                raise LoopUnsupported("atribuição a algo que não é variável simples")
            mod.add(rd["name"])

    for part in [cond, inc if loop["kind"] == "ForStmt" else {}, lbody]:
        if part:
            _walk(part, visit)
    V = [n for n, _ in scope if n in mod]
    for n, t in scope:
        try:
            _nondet(t)
        except MiterError:
            if n in V:
                raise LoopUnsupported(f"tipo não suportado para {n}: {t}")
    return LoopInfo(spec.name, _norm(spec.ret), [(p.name, _norm(p.type)) for p in spec.params], scope, pro,
                    cond_t, step, body_t, suffix, V, kind, src[b0 + 1:b1 - 1])
