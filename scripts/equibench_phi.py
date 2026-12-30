"""Estágio LLM do certificado de divergência: o LLM PROPÕE a pré-condição φ do laço; quem DECIDE é o verificador.

Para cada programa do lote cuja consulta de UB ficou sem resposta (UNWIND/timeout/ERRO):
  1. triagem nativa: acha o rótulo de laço "quente" (o primeiro a chegar a N chegadas) e registra o estado das globais;
     programa que termina (nenhum rótulo chega a N) não gasta chamada de LLM;
  2. cada proponente (Gemini e Claude, independentes) recebe o código + observações e devolve JSON com φ;
  3. cadeia de portões ANTES do ESBMC: G0 pureza sintática de φ, G1 compilação dos harness, G2 execução nativa
     (φ vale em N chegadas, UBSan+ASan); só então ESBMC (init+step em z3 e bitwuzla + vacuidade);
  4. falha de portão vira retroalimentação textual na tentativa seguinte (máx. --max-tent por proponente);
  5. cota esgotada de um proponente (HTTP 429/quota/crédito) NÃO para o experimento: o outro segue.
A tabela feita à mão (configs/equibench_div_certs.csv) NUNCA é mostrada ao LLM; serve só para comparar no fim.
Todo certificado usa o modo ESTRITO (parâmetros e locais sorteados; ver equibench_div.endurecer).
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import equibench_batch as B  # noqa: E402
import equibench_div as D  # noqa: E402

SNAPS = (1, 2, 1000, 100000)
MAX_FUNC_CHARS = 12000
MAX_CALLEE_CHARS = 6000

SISTEMA = (
    "Você é um assistente de verificação formal de programas C gerados pelo Csmith. Você só PROPÕE; um verificador "
    "(ESBMC, execução nativa com sanitizers) decide. O programa contém um laço implementado com `goto` que NÃO termina. "
    "Tarefa: propor uma pré-condição φ (expressão C pura, sem efeitos colaterais, sem chamadas de função) sobre "
    "variáveis globais e/ou parâmetros e locais da função tal que:\n"
    "  (i) φ vale TODA vez que a execução chega ao rótulo indicado;\n"
    "  (ii) partindo de QUALQUER estado em que φ vale no rótulo, uma passada pelo corpo volta ao rótulo com φ válida "
    "e sem sair da função.\n"
    "Todo parâmetro ou local citado em φ ou usado depois do rótulo deve estar em `havoc_extra` como \"nome:tipo\" "
    "(vetores: \"nome#4x3:tipo\"); globais inteiras já são sorteadas automaticamente. Parâmetros ponteiro são fixados "
    "pelo verificador. φ deve ser FORTE o bastante para o passo valer (inclua paridades, igualdades e limites que o "
    "corpo usa) e VERDADEIRA nas observações dadas. NÃO escreva raciocínio nem texto fora do JSON; `explicacao` tem no "
    "máximo uma frase. Responda SOMENTE com JSON: "
    '{"phi": "<expressão C>", "havoc_extra": ["nome:tipo"], "callargs": "<argumentos da chamada, opcional>", '
    '"explicacao": "<uma frase>"}'
)


# ------------------------------------------------------------------ reescrita de laços `for` vazios

def _fecha(src: str, i: int) -> int:
    """Índice logo após o delimitador que fecha o aberto em src[i] ( ( ou { )."""
    ab, fe = src[i], {"(": ")", "{": "}"}[src[i]]
    d = 0
    for j in range(i, len(src)):
        if src[j] == ab:
            d += 1
        elif src[j] == fe:
            d -= 1
            if d == 0:
                return j + 1
    raise ValueError("delimitador sem fechamento")


def reescreve_for_vazio(src: str) -> str:
    """`for (init; cond; incr) {}` -> `{ init; lbl_cert_K: if (cond) { incr; goto lbl_cert_K; } }` (laço com goto, que o
    certificado sabe tratar). Só corpo vazio; init com declaração fica como está."""
    out, pos, k = [], 0, 0
    for m in re.finditer(r"\bfor\s*\(", src):
        if m.start() < pos:
            continue
        ab = m.end() - 1
        try:
            fim = _fecha(src, ab)
        except ValueError:
            continue
        cab = src[ab + 1:fim - 1]
        resto = src[fim:]
        mb = re.match(r"\s*(\{\s*\}|;)", resto)
        if not mb:
            continue
        d, cur, tops = 0, "", []
        for ch in cab:
            d += {"(": 1, "[": 1, "{": 1, ")": -1, "]": -1, "}": -1}.get(ch, 0)
            if ch == ";" and d == 0:
                tops.append(cur)
                cur = ""
            else:
                cur += ch
        tops.append(cur)
        if len(tops) != 3 or re.search(r"\b" + D.INT + r"\s+\w+\s*=", tops[0]):
            continue
        ini, cond, inc = (t.strip() for t in tops)
        k += 1
        lbl = "lbl_cert_%d" % k
        novo = "{ %s\n%s: if (%s) { %s goto %s; } }" % ((ini + ";") if ini else "", lbl, cond or "1",
                                                          (inc + ";") if inc else "", lbl)
        out.append(src[pos:m.start()])
        out.append(novo)
        pos = fim + mb.end()
    out.append(src[pos:])
    return "".join(out)


# ------------------------------------------------------------------ funções, rótulos candidatos

def funcoes(src: str) -> dict[str, tuple[int, int]]:
    """nome -> (início do corpo, fim do corpo) das funções func_N."""
    out = {}
    for m in re.finditer(r"(?m)^[A-Za-z_][^;{}=]*?\b(func_\d+)\s*\([^;{}]*\)\s*\{", src):
        i = m.end() - 1
        out[m.group(1)] = (m.end(), _fecha(src, i) - 1)
    return out


def candidatos(src: str) -> list[tuple[str, str]]:
    """(função, rótulo) com `goto rótulo;` DEPOIS da definição do rótulo (salto para trás = laço)."""
    out = []
    for f, (a, b) in funcoes(src).items():
        corpo = src[a:b]
        for m in re.finditer(r"(?m)^\s*(\w+)\s*:(?!:)", corpo):
            lbl = m.group(1)
            if lbl in ("default",) or re.search(r"\bgoto\s+%s\s*;" % re.escape(lbl), corpo[m.end():]):
                out.append((f, lbl))
    return out


# ------------------------------------------------------------------ triagem nativa

def _globais_snap(src: str) -> list[str]:
    h, _ = D.havoc_auto(src)
    nomes = []
    for it in [x for x in h.split(",") if x]:
        lv = it.rsplit(":", 1)[0]
        if "#" not in lv:
            nomes.append(lv)
    return nomes


def instrumenta(src: str, cands: list[tuple[str, str]], n: int) -> str:
    glob = _globais_snap(src)
    pr = "".join('fprintf(stderr," %s=%%lld",(long long)%s);' % (g, g) for g in glob)
    helper = (
        "#include <stdio.h>\n#include <stdlib.h>\n#include <unistd.h>\n"
        "static long long __eqb_c[%d];\n"
        "static void __eqb_hit(int i){ long long c=++__eqb_c[i];\n"
        "  if(c==1||c==2||c==1000||c==100000||c==%d){ fprintf(stderr,\"SNAP %%d %%lld\",i,c); %s fprintf(stderr,\"\\n\"); }\n"
        "  if(c==%d){ fprintf(stderr,\"HOT %%d\\n\",i); _exit(0); } }\n" % (len(cands), n, pr, n))
    ini = min(re.search(r"(?m)^[A-Za-z_][^;{}=]*?\b%s\s*\(" % re.escape(f), src).start() for f, _ in cands)
    s = src[:ini] + helper + src[ini:]
    for i, (f, lbl) in enumerate(cands):
        s, k = re.subn(r"(?m)^(\s*%s\s*:)(?!:)" % re.escape(lbl), r"\1 __eqb_hit(%d);" % i, s, count=1)
        if k != 1:
            raise ValueError("rótulo %s não instrumentado" % lbl)
    return s


@dataclass
class Triagem:
    funcao: str = ""
    rotulo: str = ""
    obs: list[tuple[int, dict]] = field(default_factory=list)     # (n-ésima chegada, {global: valor})
    motivo: str = ""

    @property
    def quente(self) -> bool:
        return bool(self.rotulo)


def triagem(src: str, inc: list[str], saida: Path, n: int = 1_000_000, timeout: int = 60) -> Triagem:
    t = Triagem()
    c = candidatos(src)
    if not c:
        t.motivo = "sem rótulo de laço (goto para trás)"
        return t
    try:
        s = instrumenta(src, c, n)
    except ValueError as e:
        t.motivo = str(e)
        return t
    saida.parent.mkdir(parents=True, exist_ok=True)
    arq = saida.with_suffix(".c")
    arq.write_text(s, encoding="utf-8")
    exe = "clang"
    r = subprocess.run([exe, "-w", "-O1", *inc, str(arq), "-o", str(saida), "-lm"], capture_output=True, text=True)
    if r.returncode:
        t.motivo = "compilação da triagem: " + r.stderr[:160]
        return t
    try:
        p = subprocess.run([str(saida)], capture_output=True, text=True, timeout=timeout)
        err = p.stderr
    except subprocess.TimeoutExpired as e:
        err = (e.stderr.decode() if isinstance(e.stderr, bytes) else (e.stderr or ""))
        t.motivo = "triagem: tempo esgotado sem rótulo chegar a N"
    m = re.search(r"^HOT (\d+)$", err, re.M)
    if not m:
        t.motivo = t.motivo or "nenhum rótulo chegou a %d chegadas (o programa termina ou é lento)" % n
        return t
    i = int(m.group(1))
    t.funcao, t.rotulo = c[i]
    for ln in err.splitlines():
        mm = re.match(r"SNAP (\d+) (\d+)(.*)$", ln)
        if mm and int(mm.group(1)) == i:
            vals = {k: int(v) for k, v in re.findall(r"(\w+)=(-?\d+)", mm.group(3))}
            t.obs.append((int(mm.group(2)), vals))
    return t


# ------------------------------------------------------------------ contexto e prompt

def numera(txt: str, ini: int = 1) -> str:
    return "\n".join("%4d  %s" % (i, ln) for i, ln in enumerate(txt.split("\n"), ini))


def texto_funcao(src: str, f: str) -> str:
    a, b = funcoes(src)[f]
    cab = src.rfind("\n", 0, a - 1) + 1
    return src[cab:b + 1]


def globais_citadas(src: str, trecho: str) -> list[str]:
    nomes = sorted(set(re.findall(r"\bg_\d+\b", trecho)), key=lambda x: int(x[2:]))
    out = []
    for g in nomes:
        m = re.search(r"(?m)^static[^\n;]*\b%s\b[^\n;]*;[^\n]*$" % g, src)
        if m:
            out.append(m.group(0).strip())
    return out


def callees(src: str, f: str, trecho: str) -> str:
    out, tot = [], 0
    for g in dict.fromkeys(re.findall(r"\b(func_\d+)\s*\(", trecho)):
        if g == f or g not in funcoes(src):
            continue
        t = texto_funcao(src, g)
        if tot + len(t) > MAX_CALLEE_CHARS:
            out.append("/* %s omitida (limite de tamanho) */" % g)
            continue
        out.append(t)
        tot += len(t)
    return "\n\n".join(out)


def observacoes(tri: Triagem) -> str:
    if not tri.obs:
        return "(sem observações)"
    nomes = sorted({k for _, v in tri.obs for k in v}, key=lambda x: int(re.sub(r"\D", "", x) or 0))
    const, var = [], []
    for k in nomes:
        vs = [v[k] for _, v in tri.obs if k in v]
        (const if len(set(vs)) == 1 else var).append((k, vs))
    ls = ["Chegadas observadas ao rótulo %s: %s" % (tri.rotulo, ", ".join(str(n) for n, _ in tri.obs))]
    if const:
        ls.append("Constantes em todas as chegadas: " + ", ".join("%s=%d" % (k, vs[0]) for k, vs in const))
    if var:
        ls.append("Variam (valor em cada chegada, mesma ordem): " + "; ".join("%s=%s" % (k, vs) for k, vs in var))
    return "\n".join(ls)


def escopo_txt(src: str, tri: Triagem) -> str:
    """Nomes que existem NO RÓTULO: parâmetros e locais inteiros declarados antes dele."""
    try:
        ps = D.parse_params(src, tri.funcao)
        loc = D.locais_antes(src, tri.funcao, tri.rotulo)
    except Exception:
        return ""
    pi = ["%s:%s" % (p["nome"], p["tipo"]) for p in ps if not p["ptr"] and not p["agregado"]]
    pp = [p["nome"] for p in ps if p["ptr"]]
    ls = ["Escopo no rótulo %s: parâmetros inteiros: %s; parâmetros ponteiro (fixos, não sorteados): %s; locais inteiros declarados antes do rótulo: %s." % (
        tri.rotulo, ", ".join(pi) or "(nenhum)", ", ".join(pp) or "(nenhum)", ", ".join(loc) or "(nenhum)")]
    ls.append("Variáveis declaradas DEPOIS do rótulo ou em blocos internos não existem no rótulo (são recriadas a cada passada): "
              "NÃO as cite em φ nem em havoc_extra.")
    return " ".join(ls)


def monta_prompt(src: str, tri: Triagem, feedback: list[str]) -> str:
    fn = texto_funcao(src, tri.funcao)
    if len(fn) > MAX_FUNC_CHARS:
        fn = fn[:MAX_FUNC_CHARS] + "\n/* ... truncada ... */"
    params = D.parse_params(src, tri.funcao)
    sig = ", ".join("%s%s %s" % (p["tipo"], " *" if p["ptr"] else "", p["nome"]) for p in params) or "void"
    partes = [
        "Função com o laço: %s(%s). Rótulo do laço: %s (laço feito com `goto %s;`)." % (tri.funcao, sig, tri.rotulo, tri.rotulo),
        "Código da função:\n" + fn,
    ]
    g = globais_citadas(src, fn)
    if g:
        partes.append("Declarações das globais citadas:\n" + "\n".join(g))
    c = callees(src, tri.funcao, fn)
    if c:
        partes.append("Funções chamadas:\n" + c)
    esc = escopo_txt(src, tri)
    if esc:
        partes.append(esc)
    partes.append("Observações da execução nativa:\n" + observacoes(tri))
    if feedback:
        partes.append("Suas propostas anteriores foram REJEITADAS pelos portões do verificador. Corrija:\n" +
                      "\n".join("- tentativa %d: %s" % (i + 1, f) for i, f in enumerate(feedback)))
    partes.append("Devolva somente o JSON.")
    return "\n\n".join(partes)


# ------------------------------------------------------------------ contra-exemplo nativo para PHI_VIOLADO

def contra_exemplo(src: str, tri: Triagem, phi: str, inc: list[str], saida: Path, a) -> str:
    """Roda o programa real avaliando φ em CADA chegada ao rótulo; devolve a 1ª chegada em que φ é falsa, com o estado das
    globais citadas na função (e o da chegada 1, para contraste). '' se não der para reproduzir."""
    try:
        fn = texto_funcao(src, tri.funcao)
        nomes = [g for g in _globais_snap(src) if re.search(r"\b%s\b" % g, fn)][:40]
        pr = "".join('fprintf(stderr," %s=%%lld",(long long)%s);' % (g, g) for g in nomes)
        bloco = (" { static long long __ce_n; ++__ce_n; if (__ce_n == 1) { fprintf(stderr,\"ARR1\"); %s fprintf(stderr,\"\\n\"); }"
                 " if (!(%s)) { fprintf(stderr,\"VIOL %%lld\", __ce_n); %s fprintf(stderr,\"\\n\"); _exit(0); }"
                 " if (__ce_n >= %d) _exit(0); }" % (pr, phi, pr, a.gate_n))
        s, k = re.subn(r"(?m)^(\s*%s\s*:)(?!:)" % re.escape(tri.rotulo), lambda m: m.group(1) + bloco, src, count=1)
        if k != 1:
            return ""
        s = "#include <stdio.h>\n#include <unistd.h>\n" + s
        saida.parent.mkdir(parents=True, exist_ok=True)
        arq = saida.with_suffix(".c")
        arq.write_text(s, encoding="utf-8")
        r = subprocess.run(["clang", "-w", "-O0", *inc, str(arq), "-o", str(saida), "-lm"], capture_output=True, text=True)
        if r.returncode:
            return ""
        err = subprocess.run([str(saida)], capture_output=True, text=True, timeout=a.timeout_tri).stderr
        v = re.search(r"^VIOL (\d+)(.*)$", err, re.M)
        a1 = re.search(r"^ARR1(.*)$", err, re.M)
        if not v:
            return ""
        return ("Contra-exemplo real: φ é FALSA na chegada nº %s ao rótulo, com o estado:%s. Na chegada 1 o estado era:%s." %
                (v.group(1), v.group(2), a1.group(1) if a1 else " (não registrado)"))
    except Exception:
        return ""


# ------------------------------------------------------------------ resposta do LLM e portão G0

def valida_phi(phi: str) -> str:
    """'' se φ é uma expressão C pura aceitável; senão o motivo (vira retroalimentação)."""
    if not phi or not phi.strip():
        return "φ vazia"
    if len(phi) > 300:
        return "φ longa demais (>300 caracteres)"
    if re.search(r"[;{}#\"'\\]|/\*|//|__ESBMC", phi):
        return "φ contém caracteres proibidos (; { } # aspas, comentário ou __ESBMC)"
    if re.search(r"\+\+|--", phi):
        return "φ não pode ter ++ ou --"
    if re.search(r"(?<![=!<>])=(?!=)", phi):
        return "φ não pode ter atribuição (use ==)"
    for m in re.finditer(r"\b([A-Za-z_]\w*)\s*\(", phi):
        if not re.fullmatch(D.INT, m.group(1)):
            return "φ não pode chamar função (%s(...)); casts de tipo inteiro são permitidos" % m.group(1)
    return ""


def parse_resposta(txt: str) -> dict | None:
    t = (txt or "").strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    try:
        d = json.loads(t)
    except Exception:
        m = re.search(r"\{.*\}", t, re.S)
        if not m:
            return None
        try:
            d = json.loads(m.group(0))
        except Exception:
            return None
    if not isinstance(d, dict) or not isinstance(d.get("phi"), str):
        return None
    he = d.get("havoc_extra") or []
    if not isinstance(he, list) or not all(isinstance(x, str) for x in he):
        return None
    return {"phi": d["phi"].strip(), "havoc_extra": [x.strip() for x in he],
            "callargs": str(d.get("callargs") or "").strip(), "explicacao": str(d.get("explicacao") or "")[:300]}


def valida_havoc_extra(itens: list[str]) -> str:
    for x in itens:
        m = re.fullmatch(r"([A-Za-z_]\w*)(#\d+(?:x\d+)*)?:\s*(.+)", x)
        if not m or not re.fullmatch(D.INT, m.group(3).strip()):
            return "havoc_extra inválido: %r (use \"nome:tipo\" ou \"nome#4x3:tipo\" com tipo inteiro)" % x
    return ""


# ------------------------------------------------------------------ proponentes (contagem, cota, failover)

def classe_erro(msg: str) -> str:
    """quota | transitorio. Cota/crédito esgotado desliga o modelo; o resto é tentado de novo."""
    m = msg.lower()
    if ("429" in m and any(w in m for w in ("quota", "billing", "resource_exhausted", "exhausted"))) \
            or "credit balance" in m or "desativado nesta execução" in m or "billing" in m:
        return "quota"
    return "transitorio"


class Proponente:
    """Embrulha um cliente LLM (LoggedClient): conta chamadas reais x cache, tokens e tempo; marca o estado."""

    COOLDOWN_S = 300                     # indisponibilidade (503 etc.) é temporária: o modelo volta a ser tentado depois

    def __init__(self, nome: str, cliente, max_chamadas: int | None = None, cooldown_s: float | None = None):
        self.nome, self.cliente, self.max_chamadas = nome, cliente, max_chamadas
        self.cooldown_s = self.COOLDOWN_S if cooldown_s is None else cooldown_s
        self.ate = 0.0
        self.pausas = 0
        self.estado = "ativo"            # ativo | esgotado | indisponivel
        self.motivo = ""
        self.reais = self.cache = self.tok_in = self.tok_out = 0
        self.tempo = 0.0
        self.falhas_seguidas = 0
        self.lock = threading.Lock()

    @property
    def ativo(self) -> bool:
        if self.estado == "indisponivel" and time.time() >= self.ate:     # fim da pausa: tenta de novo
            self.estado, self.falhas_seguidas = "ativo", 0
        return self.estado == "ativo"

    def pergunta(self, sistema: str, prompt: str) -> tuple[str | None, str]:
        """(texto, '') ou (None, motivo). Atualiza estado."""
        with self.lock:
            if not self.ativo:
                return None, "modelo %s %s" % (self.nome, self.estado)
            if self.max_chamadas is not None and self.reais >= self.max_chamadas:
                self.estado, self.motivo = "esgotado", "limite simulado de %d chamadas" % self.max_chamadas
                return None, self.motivo
        try:
            r = self.cliente.complete(sistema, prompt)
        except Exception as e:                                      # LLMError ou rede
            c = classe_erro(str(e))
            with self.lock:
                if c == "quota":
                    self.estado, self.motivo = "esgotado", str(e)[:200]
                else:
                    self.falhas_seguidas += 1
                    if self.falhas_seguidas >= 3:
                        self.estado, self.motivo = "indisponivel", str(e)[:200]
                        self.ate = time.time() + self.cooldown_s
                        self.pausas += 1
            return None, "erro do modelo (%s): %s" % (c, str(e)[:160])
        with self.lock:
            self.falhas_seguidas = 0
            if getattr(r, "cached", False):
                self.cache += 1
            else:
                self.reais += 1
                self.tempo += float(getattr(r, "elapsed_s", 0.0) or 0.0)
            self.tok_in += int(getattr(r, "tokens_in", 0) or 0)
            self.tok_out += int(getattr(r, "tokens_out", 0) or 0)
        return r.text, ""


# ------------------------------------------------------------------ uma proposta e o ciclo de tentativas

def _validador_de(a):
    """Portão GV (validador interno de φ, entre G1 e G2). None se --validador off."""
    if getattr(a, "validador", "off") == "off":
        return None
    import sys as _sys
    _p = str(Path(__file__).resolve().parent / "validacao" / "phi_ir")
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
    import integra
    return integra.fabrica(python=getattr(a, "validador_python", None), timeout=getattr(a, "validador_timeout", 120))


def tenta_phi(arq: Path, tri: Triagem, prop: dict, inc: list[str], outdir: Path, a) -> dict:
    """Roda os portões G0..G3 sobre uma proposta. {'ok': bool, 'etapa': str, 'detalhe': str, 'cert': dict|None}"""
    erro = valida_phi(prop["phi"]) or valida_havoc_extra(prop["havoc_extra"])
    if erro:
        return {"ok": False, "etapa": "G0", "detalhe": erro, "cert": None}
    havoc = ",".join(["@auto"] + prop["havoc_extra"])
    spec = D.Spec(pair=0, lado="X", funcao=tri.funcao, rotulo=tri.rotulo, ancora=tri.rotulo + ":",
                  callargs=prop["callargs"], phi=prop["phi"], havoc=havoc, unwind=a.unwind, estrito=True)
    cert = D.certificar(arq, spec, inc, outdir, a.timeout, a.gate_n, a.gate_t, getattr(a, "gate_san", True), gate_antes=True,
                        validador=_validador_de(a), validador_ativo=(getattr(a, "validador", "off") == "ativo"))
    if cert["estado"] == "diverge":
        return {"ok": True, "etapa": "G3", "detalhe": cert["detalhe"], "cert": cert}
    d = cert["detalhe"]
    etapa = ("G1" if d.startswith("compilacao") else "GV" if d.startswith("validador") else "G2" if d.startswith("gate") else "G3")
    return {"ok": False, "etapa": etapa, "detalhe": d, "cert": cert}


def feedback_de(r: dict, tri: Triagem, escopo: str = "") -> str:
    d, e = r["detalhe"], r["etapa"]
    if e == "G0":
        return d
    if e == "G1":
        m = re.search(r"undeclared identifier '(\w+)'", d)
        if m:
            return ("o nome %s NÃO existe no rótulo %s (é de outro escopo, foi declarado depois do rótulo ou não existe): retire-o de φ "
                    "e de havoc_extra. %s" % (m.group(1), tri.rotulo, escopo))
        return "o harness não compilou (nomes inexistentes? tipos?): " + d[-240:]
    if e == "GV":
        return ("o validador interno (execução simbólica de UMA passada a partir do rótulo %s) recusou φ: %s. "
                "O estado indicado satisfaz φ e viola a obrigação; ajuste φ (e havoc_extra) para excluí-lo ou fortaleça φ"
                % (tri.rotulo, d[len("validador: "):][:400]))
    if "PHI_VIOLADO" in d:
        return "φ é FALSA em alguma chegada real ao rótulo %s (execução nativa): enfraqueça-a" % tri.rotulo
    if "step" in d and "saida" in d:
        return ("obrigação step falhou: a partir de um estado com φ, uma passada pelo corpo pode SAIR da função (chegar ao "
                "return) em vez de voltar ao rótulo; φ é fraca demais: acrescente o que obriga o `goto` a ser tomado "
                "(condição do `if` que fecha o laço) e o que o corpo usa nesse caminho")
    if "SAIU" in d or "saida" in d:
        return "a execução saiu da função/programa em vez de ficar no laço: φ está errada ou o laço não é infinito aqui"
    if d.startswith("gate: SANITIZER"):
        return "o sanitizer achou UB na execução nativa: " + d[:160]
    if "init" in d:
        return "obrigação init falhou: φ não vale na primeira chegada ao rótulo (%s)" % d
    if "step" in d and "vacuidade" not in d:
        return ("obrigação step falhou (%s): φ é fraca demais, o passo pode violar φ ou sair do laço a partir de um "
                "estado qualquer que satisfaça φ; fortaleça-a (paridades, igualdades, limites usados no corpo) e liste "
                "em havoc_extra tudo que for local/parâmetro" % d)
    if "vacuidade" in d:
        return "φ é inalcançável com o sorteio dos parâmetros/locais (passo vazio): φ contraditória ou cita local fora de havoc_extra"
    return d[:200]


def resolve_programa(arq: Path, tri: Triagem, prop_obj: Proponente, inc, outdir: Path, a, src: str) -> dict:
    """Ciclo de até a.max_tent tentativas com um proponente. Retorna o resumo."""
    res = {"modelo": prop_obj.nome, "tentativas": 0, "ok": False, "phi": "", "etapa_final": "", "detalhe": "",
           "rejeicoes": []}
    fb: list[str] = []
    for k in range(1, a.max_tent + 1):
        if not prop_obj.ativo:
            res["detalhe"] = res["detalhe"] or "modelo %s %s: %s" % (prop_obj.nome, prop_obj.estado, prop_obj.motivo)
            break
        txt, erro = prop_obj.pergunta(SISTEMA, monta_prompt(src, tri, fb))
        if txt is None:
            res["detalhe"] = erro
            if prop_obj.ativo:                                           # falha transitória: gasta a tentativa
                res["tentativas"] += 1
                fb.append("(a chamada anterior falhou; tente de novo)")
                continue
            break
        res["tentativas"] += 1
        prop = parse_resposta(txt)
        if not prop:
            fb.append("a resposta não era JSON válido com a chave \"phi\"; responda só o JSON pedido")
            res["rejeicoes"].append("G0: JSON inválido (%d caracteres, fim=%r)" % (len(txt), txt[-50:]))
            res["etapa_final"], res["detalhe"] = "G0", "JSON inválido"
            continue
        r = tenta_phi(arq, tri, prop, inc, outdir / f"{prop_obj.nome}_t{k}", a)
        res["phi"], res["etapa_final"], res["detalhe"] = prop["phi"], r["etapa"], r["detalhe"]
        if r["ok"]:
            res["ok"] = True
            res["cert"] = r["cert"]
            res["prop"] = prop
            return res
        ft = feedback_de(r, tri, escopo_txt(src, tri))
        ce = ""
        if "PHI_VIOLADO" in r["detalhe"]:
            ce = contra_exemplo(src, tri, prop["phi"], inc, outdir / f"{prop_obj.nome}_t{k}" / "ce", a)
            ft += " " + ce
        res["rejeicoes"].append("%s: φ=%s: %s%s" % (r["etapa"], prop["phi"][:90], r["detalhe"][:120], (" || " + ce[:260]) if ce else ""))
        fb.append("φ = %s → %s" % (prop["phi"], ft.strip()))
    return res


# ------------------------------------------------------------------ lote

COLUNAS = ["pair", "lado", "arq", "estado_ub", "quente", "funcao", "rotulo", "motivo_triagem", "modelos_ativos",
           "vencedor", "substituto", "phi", "tempo_s"] + \
          [f"{m}_{c}" for m in ("gemini", "claude", "openai") for c in
           ("estado", "tentativas", "chamadas", "cache", "tok_in", "tok_out", "resultado", "etapa", "rejeicoes")]


def alvos(csv_path: Path, workdir: Path, pares: set[int] | None) -> list[tuple[int, str, Path, str]]:
    """(pair, lado, arquivo, estado) dos programas cuja consulta de UB ficou sem resposta."""
    out = []
    with csv_path.open(encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            pid = int(r["pair"])
            if pares and pid not in pares:
                continue
            for X in ("A", "B"):
                if r.get(f"ub_{X.lower()}_z3") in ("UNWIND", "timeout", "ERRO"):
                    f = workdir / f"miter_{pid}_ub{X}.c"
                    if f.exists():
                        out.append((pid, X, f, r.get(f"ub_{X.lower()}_z3")))
    return out


def processa(alvo, props: dict[str, Proponente], inc, a) -> dict:
    pid, X, f, est = alvo
    t0 = time.time()
    row = {c: "" for c in COLUNAS}
    row.update(pair=pid, lado=X, arq=f.name, estado_ub=est, modelos_ativos="")
    base = {m: (p.reais, p.cache, p.tok_in, p.tok_out) for m, p in props.items()}
    outdir = a.out_dir / f"phi_{pid}_{X}"
    try:
        src = D.aplica_subs(f.read_text(encoding="utf-8"), [])
        src = reescreve_for_vazio(src)
        arq = outdir / "base.c"
        outdir.mkdir(parents=True, exist_ok=True)
        arq.write_text(src, encoding="utf-8")
        tri = triagem(src, inc, outdir / "triagem", a.gate_n, a.timeout_tri)
        row.update(quente=int(tri.quente), funcao=tri.funcao, rotulo=tri.rotulo, motivo_triagem=tri.motivo)
        if tri.quente:
            res = {}
            if a.modo == "portfolio":
                with ThreadPoolExecutor(max_workers=len(props)) as ex:           # independentes: nenhum espera pelo outro
                    futs = {m: ex.submit(resolve_programa, arq, tri, p, inc, outdir, a, src) for m, p in props.items()}
                    res = {m: fu.result() for m, fu in futs.items()}
            else:                                                                # primeiro: tenta em ordem, o seguinte só se o anterior falhar
                for m, p in props.items():
                    res[m] = resolve_programa(arq, tri, p, inc, outdir, a, src)
                    if res[m]["ok"]:
                        break
            ok = [m for m, r in res.items() if r["ok"]]
            row["modelos_ativos"] = ",".join(m for m, p in props.items() if p.ativo)
            for m, r in res.items():
                row[f"{m}_resultado"] = "certificou" if r["ok"] else "rejeitado"
                row[f"{m}_tentativas"] = r["tentativas"]
                row[f"{m}_etapa"] = r["etapa_final"]
                row[f"{m}_rejeicoes"] = " | ".join(r["rejeicoes"])[:1500]
            if ok:
                w = ok[0]
                row["vencedor"], row["phi"] = w, res[w]["prop"]["phi"]
                outros = [m for m, p in props.items() if m != w]
                row["substituto"] = int(any(not props[m].ativo for m in outros))
    except Exception as e:
        row["motivo_triagem"] = ("erro: %s" % e)[:200]
    for m, p in props.items():
        r0, c0, i0, o0 = base[m]
        row[f"{m}_estado"] = p.estado
        row[f"{m}_chamadas"] = p.reais - r0
        row[f"{m}_cache"] = p.cache - c0
        row[f"{m}_tok_in"] = p.tok_in - i0
        row[f"{m}_tok_out"] = p.tok_out - o0
    row["tempo_s"] = round(time.time() - t0, 1)
    return row


def compara_tabela(rows: list[dict], tabela_csv: Path) -> list[str]:
    tab = D.carregar_tabela(tabela_csv)
    ls = []
    for r in rows:
        sp = tab.get((int(r["pair"]), r["lado"]))
        if sp is None:
            continue
        ls.append("par %s%s: LLM(%s)=%r | tabela=%r" % (r["pair"], r["lado"], r["vencedor"] or "-", r["phi"], sp.phi))
    return ls


def completo(r: dict, modelos: list[str]) -> bool:
    """Linha do CSV que não precisa ser refeita: sem rótulo quente, ou todos os modelos pedidos terminaram a linha ativos."""
    if str(r.get("quente")) == "0":
        return True
    return all(r.get(f"{m}_estado") == "ativo" for m in modelos)


def _z(v):
    return None if v in (None, "", "-") else v


def veredito_pares(rows: list[dict], csv_lote: Path) -> list[dict]:
    """Veredito por par com o que o LLM certificou, SEM usar a tabela manual: estados de UB vêm das colunas ub_*
    do CSV do lote (consulta bruta); lado certificado vira `diverge`; compor_ub aplica a política.
    veredito_lote = o que o CSV do lote já tinha (inclui a tabela manual, se foi usada)."""
    cert = {(int(r["pair"]), r["lado"]): r for r in rows if r.get("vencedor")}
    pares = sorted({int(r["pair"]) for r in rows})
    base = {}
    with Path(csv_lote).open(encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            base[int(r["pair"])] = r
    out = []
    for pid in pares:
        r = base.get(pid)
        if r is None:
            continue
        est = {}
        for X in ("A", "B"):
            x = X.lower()
            est[X] = B.estado_ub(_z(r.get(f"ub_{x}_z3")), _z(r.get(f"ub_{x}_bw")), r.get(f"ub_{x}_nat") or "erro")
        antes = dict(est)
        quem = []
        for X in ("A", "B"):
            c = cert.get((pid, X))
            if c:
                est[X] = "diverge"
                quem.append("%s:%s" % (X, c["vencedor"]))
        if not quem:
            v, c, m = r["veredito"], r.get("classe", ""), "nenhum programa certificado pelo LLM"
        else:
            v, c, m = B.compor_ub(est["A"], est["B"], None)
        out.append({"pair": pid, "estado_a_antes": antes["A"], "estado_b_antes": antes["B"], "certificados_llm": " ".join(quem),
                    "veredito_llm": v, "classe_llm": c, "motivo_llm": m, "veredito_lote": r["veredito"],
                    "classe_lote": r.get("classe", ""), "rotulo": r.get("rotulo", "")})
    return out


def cria_proponentes(a) -> dict[str, Proponente]:
    from mafec.config import load_config
    from mafec.llm.client import make_clients
    cfg = load_config(a.config)
    if a.llm_dir:
        cfg.llm_dir = Path(a.llm_dir)
    cfg.llm_providers = [m.strip() for m in a.modelos.split(",")]       # só constrói os modelos pedidos
    cl = {c.provider: c for c in make_clients(cfg, use_cache=not a.sem_cache)}
    for c in cl.values():                                  # o Claude truncava a resposta em 2048 tokens (JSON cortado)
        ini = getattr(c, "inner", c)
        if hasattr(ini, "max_tokens"):
            ini.max_tokens = max(int(ini.max_tokens), a.max_tokens)
    out = {}
    for m in a.modelos.split(","):
        m = m.strip()
        if m not in cl:
            raise SystemExit("modelo %r não configurado em [llm] providers (há: %s)" % (m, ", ".join(cl)))
        out[m] = Proponente(m, cl[m], a.max_chamadas_modelo.get(m))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--workdir", type=Path, required=True)
    ap.add_argument("--csv", type=Path, required=True, help="CSV do lote (colunas ub_a_z3/ub_b_z3)")
    ap.add_argument("--pairs", default="", help="lista de pares: 98,99,240")
    ap.add_argument("--modelos", default="gemini,claude")
    ap.add_argument("--modo", choices=["portfolio", "primeiro"], default="portfolio")
    ap.add_argument("--max-tent", type=int, default=3)
    ap.add_argument("--max-chamadas", default="", help="limite simulado de chamadas REAIS por modelo: gemini=5,claude=20")
    ap.add_argument("--rt", type=Path, required=True)
    ap.add_argument("--gen", type=Path, required=True)
    ap.add_argument("--unwind", type=int, default=200)
    ap.add_argument("--validador", choices=["off", "sombra", "ativo"], default="off",
                    help="portão GV (validador interno de φ) entre G1 e G2: sombra = só registra; ativo = rejeita e devolve à LLM")
    ap.add_argument("--validador-python", default=None, help="python com z3 para o validador (default: $MAFEC_VALIDADOR_PY ou o atual)")
    ap.add_argument("--validador-timeout", type=int, default=120, help="timeout (s) do validador; estourar = NAO_DECIDIDO (não rejeita)")
    ap.add_argument("--timeout", type=int, default=900)
    ap.add_argument("--timeout-tri", type=int, default=60)
    ap.add_argument("--gate-n", type=int, default=1_000_000)
    ap.add_argument("--gate-t", type=int, default=180)
    ap.add_argument("-j", type=int, default=1)
    ap.add_argument("--out", type=Path, default=Path("lote_phi.csv"))
    ap.add_argument("--out-dir", type=Path, default=None)
    ap.add_argument("--tabela", type=Path, default=None, help="tabela manual, só para comparar no fim (nunca vai ao LLM)")
    ap.add_argument("--config", type=Path, default=None)
    ap.add_argument("--llm-dir", default="")
    ap.add_argument("--sem-cache", action="store_true")
    ap.add_argument("--max-tokens", type=int, default=8192, help="teto de tokens de saída por chamada (o padrão do cliente Claude é 2048)")
    ap.add_argument("--refazer-falhas", type=Path, default=None,
                    help="CSV de uma rodada anterior: processa só os programas com rótulo quente e SEM certificado nela")
    ap.add_argument("--retomar", action="store_true", help="pula programas já presentes no --out")
    ap.add_argument("--dry-run", action="store_true", help="só triagem (sem LLM): mostra os rótulos quentes")
    a = ap.parse_args(argv)
    a.max_chamadas_modelo = {k: int(v) for k, v in (x.split("=") for x in a.max_chamadas.split(",") if x)}
    a.out_dir = a.out_dir or a.workdir / "phi"
    inc = [f"-I{a.rt}", f"-I{a.gen}"]
    pares = {int(x) for x in a.pairs.split(",") if x.strip()} or None
    lista = alvos(a.csv, a.workdir, pares)
    if a.refazer_falhas:
        with a.refazer_falhas.open(encoding="utf-8") as fh:
            falhas = {(int(r["pair"]), r["lado"]) for r in csv.DictReader(fh) if str(r["quente"]) == "1" and not r["vencedor"]}
        lista = [x for x in lista if (x[0], x[1]) in falhas]
    modelos = [m.strip() for m in a.modelos.split(",")]
    mantidas: list[dict] = []
    if a.retomar and a.out.exists():                        # refaz só o que algum modelo não pôde responder (cota, 503)
        with a.out.open(encoding="utf-8") as fh:
            mantidas = [r for r in csv.DictReader(fh) if completo(r, modelos)]
        feitos = {(int(r["pair"]), r["lado"]) for r in mantidas}
        lista = [x for x in lista if (x[0], x[1]) not in feitos]
        print("retomando: %d programas completos mantidos, %d a (re)fazer" % (len(mantidas), len(lista)))
    props = {} if a.dry_run else cria_proponentes(a)
    fh = a.out.open("w", encoding="utf-8", newline="")
    w = csv.DictWriter(fh, fieldnames=COLUNAS)
    w.writeheader()
    for r in mantidas:
        w.writerow({c: r.get(c, "") for c in COLUNAS})
    fh.flush()
    rows, lock = [], threading.Lock()

    def trabalho(al):
        r = processa(al, props, inc, a) if not a.dry_run else _dry(al, inc, a)
        with lock:
            rows.append(r)
            w.writerow(r)
            fh.flush()
            print("par %s%s: quente=%s %s/%s vencedor=%s (%.0fs)" % (r["pair"], r["lado"], r["quente"], r["funcao"],
                                                                      r["rotulo"], r["vencedor"] or "-", r["tempo_s"]), flush=True)

    with ThreadPoolExecutor(max_workers=max(1, a.j)) as ex:
        list(ex.map(trabalho, lista))
    fh.close()
    todas = mantidas + rows
    cert = sum(1 for r in todas if r["vencedor"])
    print("\n%d programas; %d certificados; %d sem rótulo quente" % (len(todas), cert, sum(1 for r in todas if str(r["quente"]) == "0")))
    for m, p in props.items():
        print("%s: estado=%s pausas(503)=%d chamadas reais=%d cache=%d tok_in=%d tok_out=%d %s" % (m, p.estado, p.pausas, p.reais, p.cache, p.tok_in, p.tok_out, p.motivo[:120]))
    if not a.dry_run and todas:
        vp = veredito_pares(todas, a.csv)
        fp = a.out.with_name(a.out.stem + "_pares.csv")
        with fp.open("w", encoding="utf-8", newline="") as f2:
            w2 = csv.DictWriter(f2, fieldnames=list(vp[0].keys()) if vp else ["pair"])
            w2.writeheader()
            w2.writerows(vp)
        mud = [r for r in vp if r["certificados_llm"]]
        print("\nVeredito por par (política atual; só pares com certificado do LLM) -> %s" % fp)
        for r in mud:
            print("  par %s: %s -> %s%s | certificados: %s | lote: %s" % (r["pair"], "A=%s B=%s" % (r["estado_a_antes"], r["estado_b_antes"]),
                  r["veredito_llm"], (" " + r["classe_llm"]) if r["classe_llm"] else "", r["certificados_llm"], r["veredito_lote"]))
    if a.tabela:
        print("\nComparação com a tabela manual:")
        print("\n".join(compara_tabela(todas, a.tabela)))
    return 0


def _dry(al, inc, a) -> dict:
    pid, X, f, est = al
    row = {c: "" for c in COLUNAS}
    row.update(pair=pid, lado=X, arq=f.name, estado_ub=est, tempo_s=0)
    t0 = time.time()
    try:
        src = reescreve_for_vazio(f.read_text(encoding="utf-8"))
        tri = triagem(src, inc, a.out_dir / f"phi_{pid}_{X}" / "triagem", a.gate_n, a.timeout_tri)
        row.update(quente=int(tri.quente), funcao=tri.funcao, rotulo=tri.rotulo, motivo_triagem=tri.motivo)
    except Exception as e:
        row["motivo_triagem"] = str(e)[:200]
    row["tempo_s"] = round(time.time() - t0, 1)
    return row


if __name__ == "__main__":
    sys.exit(main())
