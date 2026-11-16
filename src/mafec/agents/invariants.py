"""Agente de invariantes de laço (Etapa 5). O LLM PROPÕE; o verificador DECIDE.

A resposta do LLM é tratada como dado hostil:
  - só entra no verificador uma expressão que passe por `validate_expr` (gramática mínima de inteiros:
    números, variáveis do escopo, operadores aritméticos/bit a bit/lógicos/relacionais, ?: e parênteses;
    sem atribuição, chamada, `;`, aspas, colchetes ou ponto);
  - o texto é reescrito token a token com cada variável em `long long` (a invariante não pode
    sofrer overflow de `int` por conta própria);
  - o código enviado ao LLM passa por `strip_comments` (T9: comentários não chegam ao modelo).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

from mafec.auditor.c1_structure import strip_comments
from mafec.ir.loops import LoopInfo

MAX_EXPR = 400
_TOKEN = re.compile(r"\s*(?:(\d{1,18})(?![\w.])|([A-Za-z_]\w*)|(<<|>>|<=|>=|==|!=|&&|\|\||[-+*/%&|^~!<>?:()]))")


class ProposalError(ValueError):
    pass


@dataclass
class Proposal:
    invariant: str
    variant: str
    provider: str = ""
    model: str = ""
    raw: str = ""


def allowed_names(info: LoopInfo) -> set[str]:
    return {n for n, _ in info.scope} | {f"{n}__in" for n, _ in info.params}


def validate_expr(expr: str, allowed: set[str]) -> list[tuple[str, str]]:
    """Devolve a lista de tokens (tipo, texto) ou levanta ProposalError."""
    if not isinstance(expr, str) or not expr.strip():
        raise ProposalError("expressão vazia")
    if len(expr) > MAX_EXPR:
        raise ProposalError("expressão longa demais")
    pos, toks, depth = 0, [], 0
    while pos < len(expr):
        if expr[pos:].strip() == "":
            break
        m = _TOKEN.match(expr, pos)
        if not m:
            raise ProposalError(f"caractere não permitido perto de {expr[pos:pos + 12]!r}")
        pos = m.end()
        if m.group(1):
            toks.append(("num", m.group(1)))
        elif m.group(2):
            if m.group(2) not in allowed:
                raise ProposalError(f"identificador fora do escopo: {m.group(2)}")
            toks.append(("id", m.group(2)))
        else:
            op = m.group(3)
            depth += (op == "(") - (op == ")")
            if depth < 0:
                raise ProposalError("parênteses desbalanceados")
            toks.append(("op", op))
    for (k1, t1), (k2, t2) in zip(toks, toks[1:]):
        if k1 == "id" and t2 == "(":
            raise ProposalError(f"chamada de função não permitida: {t1}(")
        if k1 in ("id", "num") and k2 in ("id", "num"):
            raise ProposalError("dois operandos seguidos")
    if depth != 0 or not toks:
        raise ProposalError("parênteses desbalanceados")
    _Parser(toks).parse()
    return toks


class _Parser:
    """Gramática de expressões inteiras de C (precedência padrão). Garante expressão bem formada."""
    LEVELS = [("||",), ("&&",), ("|",), ("^",), ("&",), ("==", "!="), ("<", "<=", ">", ">="), ("<<", ">>"),
              ("+", "-"), ("*", "/", "%")]

    def __init__(self, toks):
        self.t, self.i = toks, 0

    def peek(self):
        return self.t[self.i][1] if self.i < len(self.t) else None

    def parse(self):
        self.cond()
        if self.i != len(self.t):
            raise ProposalError(f"sobra de tokens perto de {self.peek()!r}")

    def cond(self):
        self.level(0)
        if self.peek() == "?":
            self.i += 1
            self.cond()
            if self.peek() != ":":
                raise ProposalError("falta ':' no ?:")
            self.i += 1
            self.cond()

    def level(self, n):
        if n == len(self.LEVELS):
            return self.unary()
        self.level(n + 1)
        while self.peek() in self.LEVELS[n] and self.t[self.i][0] == "op":
            self.i += 1
            self.level(n + 1)

    def unary(self):
        if self.i < len(self.t) and self.t[self.i][0] == "op" and self.peek() in ("+", "-", "!", "~"):
            self.i += 1
            return self.unary()
        if self.i >= len(self.t):
            raise ProposalError("expressão incompleta")
        k, v = self.t[self.i]
        if k in ("num", "id"):
            self.i += 1
        elif v == "(":
            self.i += 1
            self.cond()
            if self.peek() != ")":
                raise ProposalError("parêntese não fechado")
            self.i += 1
        else:
            raise ProposalError(f"operando esperado, achei {v!r}")


def to_c(toks: list[tuple[str, str]]) -> str:
    """Expressão C com cada variável em long long e cada literal em LL."""
    out = []
    for k, t in toks:
        out.append(f"((long long){t})" if k == "id" else f"{t}LL" if k == "num" else t)
    return " ".join(out)


def parse_proposal(text: str, info: LoopInfo, provider: str = "", model: str = "") -> Proposal:
    a, b = text.find("{"), text.rfind("}")
    if a < 0 or b <= a:
        raise ProposalError("resposta sem objeto JSON")
    try:
        d = json.loads(text[a:b + 1])
    except json.JSONDecodeError as e:
        raise ProposalError(f"JSON inválido: {e}") from None
    inv, var = d.get("invariant"), d.get("variant")
    names = allowed_names(info)
    validate_expr(inv, names)
    validate_expr(var, names)
    return Proposal(inv.strip(), var.strip(), provider, model, text)


SYSTEM = (
    "Você é um assistente de verificação formal de programas C. Sua resposta é uma PROPOSTA que será "
    "verificada por um solver SMT; uma proposta errada é descartada, então seja preciso. Responda "
    "SOMENTE com um objeto JSON, sem texto fora dele."
)


def build_prompt(info: LoopInfo, side: str, other_src: str, domain: list[str], feedback: list[str]) -> str:
    def clean(s: str) -> str:
        return strip_comments(s)[0].strip()

    scope = ", ".join(f"{n}: {t}" for n, t in info.scope)
    snap = ", ".join(f"{n}__in" for n, _ in info.params)
    lines = [
        f"Duas funções C `{info.func}` devem ser equivalentes para todas as entradas do domínio D. "
        f"A função {side} tem um laço; a outra não.",
        f"\nDomínio D: {' && '.join(domain) if domain else '(todas as entradas do tipo)'}",
        f"\nFunção {side} (com laço), decomposta:",
        f"  prefixo (inclui o init do for): {clean(info.pro)}",
        f"  condição do laço: {clean(info.cond)}",
        f"  passo (for): {clean(info.step) or '(nenhum)'}",
        f"  corpo: {clean(info.body)}",
        f"  sufixo: {clean(info.suffix)}",
        f"\nVariáveis em escopo no laço: {scope}",
        f"Variáveis modificadas pelo laço: {', '.join(info.modified)}",
        f"Valores iniciais dos parâmetros (constantes durante todo o laço): {snap}",
        f"\nOutra função (sem laço): {clean(other_src)}",
        "\nPreciso de uma INVARIANTE e de uma VARIANTE:",
        "  1. invariante: vale no início do laço (depois do prefixo), é preservada pelo corpo+passo quando a "
        "condição é verdadeira, e, junto com a negação da condição, implica que o resultado do sufixo é igual "
        "ao da outra função;",
        "  2. variante: expressão inteira >= 0 sempre que a invariante e a condição valem, que diminui "
        "estritamente a cada iteração (prova a terminação).",
        "Regras das expressões: só inteiros; operadores + - * / % << >> & | ^ ~ ! && || == != < <= > >= ?: "
        "e parênteses; só os nomes de variáveis acima (use `x__in` para o valor inicial de um parâmetro); "
        "sem chamadas, atribuições ou literais além de decimais. Elas são avaliadas em long long (64 bits), "
        "então use multiplicação em vez de divisão quando puder (ex.: 2*s == i*(i-1)).",
        "A invariante precisa ser INDUTIVA sozinha (o solver só vê uma iteração, sem o histórico): inclua "
        "(a) as restrições do domínio D sobre os parâmetros (ex.: n >= 0 && n <= 46340), (b) a igualdade dos "
        "parâmetros que o laço não altera com o valor inicial (ex.: n == n__in) e (c) limites de cada variável "
        "do laço. Sem isso a aritmética de 64 bits pode estourar e a prova não termina.",
        'Formato: {"invariant": "<expr>", "variant": "<expr>"}',
    ]
    if feedback:
        lines.append("\nTentativas anteriores que FALHARAM (corrija):")
        lines += [f"  - {f}" for f in feedback]
    return "\n".join(lines)
