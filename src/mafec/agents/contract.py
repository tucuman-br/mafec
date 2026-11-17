"""Agente formalizador de contrato (Etapa 6). O LLM PROPÕE o domínio D; o auditor DECIDE o que vale.

Política escolhida (D30): o contrato é inferido sem humano. Por isso:
  - a assinatura (nome, tipos, parâmetros) NUNCA vem do LLM: sai do AST do clang dos dois arquivos;
  - o LLM só devolve restrições de domínio, tratadas como dado hostil: passam por `validate_expr`
    (gramática mínima de inteiros), só podem citar os parâmetros e são reescritas token a token em
    `long long` (como as invariantes);
  - o veredito sob contrato inferido nunca passa de classe B, e cada restrição precisa de uma
    justificativa verificada (auditor/c6_contract.py).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from mafec.agents.invariants import ProposalError, to_c, validate_expr
from mafec.auditor.c1_structure import _fn_types, canon_type, strip_comments
from mafec.config import Config
from mafec.ir.loops import LoopUnsupported, clang_ast
from mafec.types import FuncSpec, Param

MAX_CONJUNCTS = 6
_SUPPORTED = {"char", "signed char", "unsigned char", "short", "unsigned short", "int", "unsigned int",
              "int8_t", "uint8_t", "int16_t", "uint16_t", "int32_t", "uint32_t"}


class ContractError(ValueError):
    pass


def _defined_functions(ast: dict) -> dict[str, dict]:
    out = {}
    for n in ast.get("inner", []) or []:
        if n.get("kind") == "FunctionDecl" and n.get("name") and any(
                c.get("kind") == "CompoundStmt" for c in n.get("inner", []) or []):
            out[n["name"]] = n
    return out


def extract_signature(a_src: str, b_src: str, cfg: Config, work: Path, function: str | None = None) -> FuncSpec:
    """Assinatura determinística: a função definida nos dois arquivos, com tipos idênticos."""
    try:
        fa = _defined_functions(clang_ast(cfg, a_src, work / "sig_a"))
        fb = _defined_functions(clang_ast(cfg, b_src, work / "sig_b"))
    except LoopUnsupported as e:
        raise ContractError(f"não foi possível ler a assinatura: {e}") from None
    common = sorted(set(fa) & set(fb))
    if function:
        if function not in common:
            raise ContractError(f"{function!r} não está definida nos dois arquivos (em comum: {common})")
        name = function
    elif len(common) == 1:
        name = common[0]
    elif "f" in common:
        name = "f"
    else:
        raise ContractError(f"funções em comum: {common}; informe --function")
    ra, pa = _fn_types(fa[name])
    rb, pb = _fn_types(fb[name])
    if (ra, pa) != (rb, pb):
        raise ContractError(f"assinaturas diferentes: A {ra}({', '.join(pa)}) x B {rb}({', '.join(pb)})")
    names = [c.get("name", "") for c in fa[name].get("inner", []) or [] if c.get("kind") == "ParmVarDecl"]
    if not all(re.fullmatch(r"[A-Za-z_]\w*", n or "") for n in names) or len(set(names)) != len(names):
        raise ContractError("parâmetros sem nome ou com nome repetido")
    for t in [ra] + pa:
        if t not in _SUPPORTED:
            raise ContractError(f"tipo não suportado nesta etapa: {t!r} (aceitos: inteiros de até 32 bits)")
    if not pa:
        raise ContractError("a função não tem parâmetros: não há domínio a inferir")
    return FuncSpec(name=name, ret=ra, params=tuple(Param(n, t) for n, t in zip(names, pa)))


# ---------------------------------------------------------------- proposta

def split_conjuncts(expr: str, toks: list[tuple[str, str]]) -> list[str]:
    """Separa `a && b && c` no nível superior. Com `||` ou `?:` no nível superior fica uma só restrição."""
    depth, cut, parts, start = 0, [], [], 0
    for i, (k, t) in enumerate(toks):
        if k != "op":
            continue
        depth += (t == "(") - (t == ")")
        if depth == 0 and t in ("||", "?"):
            return [to_c(toks)]
        if depth == 0 and t == "&&":
            parts.append(toks[start:i])
            start = i + 1
    parts.append(toks[start:])
    return [to_c(p) for p in parts if p]


@dataclass
class ContractProposal:
    conjuncts: list[str]        # já reescritos em long long
    raw: list[str]              # texto original do LLM (para o relatório)
    provider: str = ""
    model: str = ""
    justification: list[str] | None = None


def parse_contract(text: str, spec: FuncSpec, provider: str = "", model: str = "") -> ContractProposal:
    a, b = text.find("{"), text.rfind("}")
    if a < 0 or b <= a:
        raise ProposalError("resposta sem objeto JSON")
    try:
        d = json.loads(text[a:b + 1])
    except json.JSONDecodeError as e:
        raise ProposalError(f"JSON inválido: {e}") from None
    dom = d.get("domain")
    if not isinstance(dom, list) or not all(isinstance(x, str) for x in dom):
        raise ProposalError('"domain" deve ser uma lista de expressões (pode ser vazia)')
    names = {p.name for p in spec.params}
    conj: list[str] = []
    for e in dom:
        toks = validate_expr(e, names)
        conj += split_conjuncts(e, toks)
    if len(conj) > MAX_CONJUNCTS:
        raise ProposalError(f"restrições demais ({len(conj)} > {MAX_CONJUNCTS})")
    just = d.get("justification")
    return ContractProposal(list(dict.fromkeys(conj)), [str(x) for x in dom], provider, model,
                            [str(x)[:200] for x in just] if isinstance(just, list) else None)


SYSTEM = (
    "Você é um assistente de verificação formal de programas C. Sua resposta é uma PROPOSTA que será "
    "auditada: cada restrição que você incluir precisa ser justificável e é testada contra divergências "
    "fora dela. Responda SOMENTE com um objeto JSON, sem texto fora dele."
)


def build_prompt(spec: FuncSpec, a_src: str, b_src: str, description: str, feedback: list[str]) -> str:
    def clean(s: str) -> str:
        return strip_comments(s)[0].strip()

    sig = f"{spec.ret} {spec.name}({', '.join(f'{p.type} {p.name}' for p in spec.params)})"
    lines = [
        f"Duas implementações C da função `{sig}` devem ser comparadas quanto à equivalência.",
        "Preciso do CONTRATO: a pré-condição (domínio D de entradas) sob a qual elas devem dar o mesmo resultado.",
        f"\nImplementação A:\n{clean(a_src)}",
        f"\nImplementação B:\n{clean(b_src)}",
    ]
    if description.strip():
        lines.append(f"\nDescrição do que a função deve fazer (dado do usuário):\n{description.strip()[:2000]}")
    lines += [
        "\nRegras do contrato:",
        "  - Use o MENOR conjunto de restrições possível, ou seja, o MAIOR domínio. NÃO estreite o domínio para "
        "esconder diferenças entre A e B: cada restrição será procurada por entradas que a violam e onde A e B "
        "divergem; restrição sem essa justificativa é removida.",
        "  - Só restrinja para: (a) evitar comportamento indefinido (overflow de inteiro com sinal, divisão por "
        "zero, deslocamento inválido) que a função deve evitar por contrato, ou (b) cumprir a descrição do usuário.",
        "  - Pode ser lista vazia se as duas devem ser equivalentes para todas as entradas.",
        "  - Expressões só com os parâmetros, inteiros, operadores + - * / % << >> & | ^ ~ ! && || == != < <= > >= "
        "?: e parênteses; sem chamadas nem atribuições. São avaliadas em long long (64 bits).",
        'Formato: {"domain": ["<expr>", ...], "justification": ["<motivo de cada expr>", ...]}',
    ]
    if feedback:
        lines.append("\nTentativas anteriores FALHARAM (corrija):")
        lines += [f"  - {f}" for f in feedback]
    return "\n".join(lines)
