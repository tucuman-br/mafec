# Reprodutibilidade do experimento: MAFEC no EquiBench DCE

Este documento descreve como repetir a avaliação dos 400 pares da categoria DCE do EquiBench, a comparação com o CPAchecker e o UAutomizer, a validação externa dos contraexemplos e a revalidação das pré-condições φ. As tabelas finais estão em `results/equibench/`; os scripts de auditoria, em `scripts/validacao/`.

**Fonte autoritativa.** Os CSVs de `results/equibench/` são os resultados usados no artigo. O lote do MAFEC foi executado no commit `508498f7f824f8c84d250e05f6111354cd7586df`. As linhas de comando abaixo seguem os parâmetros do artigo; ajuste `-j` ao hardware. Os tempos variam com a máquina e o paralelismo.

## 1. Layout do workspace

Os scripts de experimento usam a variável `MAFEC_WORKSPACE` (padrão: a pasta que contém o clone do `mafec`).
$MAFEC_WORKSPACE/
  mafec/ este repositório
  equibench/ dados e resultados brutos
    DCE_0000.parquet categoria DCE do EquiBench
    csmith_rt/runtime runtime do Csmith (headers)
    csmith_gen/ safe_math*.h gerados pelo Csmith
    lote_mafec400_v2/ diretório de trabalho do lote (inclui phi_oficial/)
  compara/
    uautomizer/UAutomizer-linux/ distribuição do UAutomizer (ou use UAUTOMIZER_DIR)
    valida/ saídas da validação externa

Variáveis opcionais: `MAFEC_WORKSPACE` (raiz acima), `UAUTOMIZER_DIR` (pasta do UAutomizer), `VAL_OUT` (saída dos validadores; padrão `$MAFEC_WORKSPACE/compara/valida`).

## 2. Ambiente

| Componente | Versão usada |
|---|---|
| Sistema | WSL, Ubuntu 26.04 |
| Python | 3.14.4 |
| ESBMC | 8.6.0 (solvers Z3 e Bitwuzla) |
| CBMC | 6.6.0 |
| CPAchecker | 4.2.2 (`--svcomp26 --64`) |
| UAutomizer | distribuição `UAutomizer-linux` (`--architecture 64bit`); registre a versão da sua cópia |
| Compiladores e ferramentas | gcc, clang (UBSan/ASan), gdb, bubblewrap (sandbox) |

Memória de cerca de 6 GB: o ESBMC roda com no máximo 2000 MB. Instale o MAFEC em um ambiente virtual (`pip install -e .`) e confira o ambiente com `scripts/check_env.sh`.

## 3. Dados

- **EquiBench DCE:** baixe `DCE_0000.parquet` do EquiBench (arXiv:2502.12466) e coloque em `equibench/`. Os dados não estão neste repositório.
- **Csmith:** `csmith_rt/runtime` é o diretório `runtime` do Csmith e `csmith_gen` guarda os `safe_math*.h`. Também não estão no repositório.

## 4. Segredos e LLMs

Copie `.env.example` para `.env` e preencha as chaves dos provedores (nomes em `.env.example` e `configs/mafec.toml`). O `.env` nunca deve ser versionado. A execução oficial do agente de divergência usou o Claude (`claude-sonnet-5-5`) e o Gemini (`gemini-3.6-flash`); a OpenAI não respondeu por falta de crédito. Cada chamada é registrada em `var/llm_oficial/calls.jsonl` (campos: `cached, model, prompt, provider, response, sha256, system, tokens_in, tokens_out, ts`). Respostas repetidas vêm de cache e não contam como chamadas reais (execução oficial: Claude 56 reais e 82 de cache; Gemini 7 reais e 8 de cache). Como as respostas das LLMs variam, uma nova execução pode certificar pares diferentes; `--sem-cache` força novas chamadas.

## 5. Etapas do MAFEC

Execute a partir de `$MAFEC_WORKSPACE/equibench`; `S=$MAFEC_WORKSPACE/mafec/scripts`.

**5.1 MAFEC sem LLM (modo programa inteiro, com estágio de UB).**

```bash
python $S/equibench_batch.py DCE_0000.parquet --rt csmith_rt/runtime --gen csmith_gen \
    --workdir lote_mafec400_v2 --csv lote400_ub.csv --ub --timeout-nat 120 --mem-esbmc 2000 -j 1 --retomar
```

**5.2 Certificado de divergência (a LLM propõe φ; o ESBMC prova).** Saídas esperadas pelos validadores: `lote_phi_oficial.csv` e `lote_mafec400_v2/phi_oficial/`.

```bash
python $S/equibench_phi.py --workdir lote_mafec400_v2 --csv lote400_ub.csv --rt csmith_rt/runtime --gen csmith_gen \
    --modelos claude,gemini,openai --modo portfolio --out lote_phi_oficial.csv --out-dir lote_mafec400_v2/phi_oficial --retomar
```

**5.3 Consolidação** (MAFEC com LLM; gera `mafec_llm_oficial_pares.csv` e `mafec_llm_oficial_modelos.csv`). O tempo por par com LLM é `tempo_s` da base mais o tempo das execuções de φ; `tempo_llm_s` informa a parcela da LLM.

```bash
python $S/equibench_consolida.py --lote <CSV base do MAFEC sem LLM> --rodadas lote_phi_oficial.csv \
    --calls $MAFEC_WORKSPACE/mafec/var/llm_oficial/calls.jsonl --saida mafec_llm_oficial
```

## 6. Comparação com CPAchecker e UAutomizer

Ambos recebem o *miter* de programa inteiro do MAFEC (a asserção de igualdade vira `reach_error()`); as adaptações ficam só no executor `equibench_compara.py`, sem alterar o MAFEC. Especificação: alcançabilidade de `reach_error()`. CPAchecker: 120 s de CPU, heap de 2000 MB; UAutomizer: 120 s de relógio, 2500 MB.

```bash
python $S/equibench_compara.py DCE_0000.parquet --todos --rt csmith_rt/runtime --gen csmith_gen \
    --ferramentas cpachecker,uautomizer --timeout 120 --heap 2000 --uaut-dir "$UAUTOMIZER_DIR" --out compara_400.csv --retomar
python $S/equibench_compara.py --resumo compara_400_final.csv --mafec-csv mafec_llm_oficial_pares.csv --tabela compara_400_final_tabela.csv
```

A rodada final junta duas execuções (a comparação de ponteiros por valor refez 254 pares): ver `scripts/equibench_junta_r2.py`.

## 7. Validação externa

Todos os scripts de `scripts/validacao/` são independentes do MAFEC (não o importam) e leem `$MAFEC_WORKSPACE`. Rótulo de cada par: o MAFEC decide; estas ferramentas apenas conferem.

| Script | O que confere | Como |
|---|---|---|
| `valida_saida.py --auto` | 141 `not_equivalent` com nativo DIFERENTE (diferença de saída) | `gdb` com *watchpoint* em `csmith_sink_` e código de saída em gcc `-O0`, gcc `-O2` e clang `-O1` |
| `valida_ub.py --auto` | UB em um só programa | UBSan (clang `-O1`) |
| `valida_ciclo.py` | pares de divergência (programa que não termina) | detecção de ciclo de estados por `ptrace` |
| `valida_diverg.py` | tentativa com verificadores de terminação do SV-COMP | resultado: não decidem os casos (UAutomizer desconhecido em ~3,5 s; CPAchecker esgota 300 s e 900 s) |
| `audita.py` | consolida a auditoria dos 148 `not_equivalent` | grava `compara/valida/auditoria_not_equivalent.csv` |
| `valida_phi.py` | revalida as obrigações INIT e STEP das φ | mesmo harness traduzido para CBMC, CPAchecker e UAutomizer |
| `valida_invariantes.py` | funil das tentativas de φ | sem argumentos; grava `funil_rejeicoes.csv` |
| `reconfere_sem_llm.py` | reconfere a linha "MAFEC sem LLM" | sem argumentos; grava `reconfere_sem_llm_mudancas.csv` |

**Revalidação das φ (`valida_phi.py`).** Regras fixadas antes da execução: resultado igual ao do ESBMC é concordância; `TIMEOUT`, `UNKNOWN` e erro são "sem decisão"; resultado oposto é discordância, inspecionada caso a caso. Esperado: φ certificada, `TRUE` em INIT e STEP; tentativa recusada pelo ESBMC (controle negativo), `TRUE` em INIT e `FALSE` em STEP. Só entram as tentativas em que a φ aparece nos dois arquivos de obrigação (35 certificadas e 9 recusadas).

```bash
cd $MAFEC_WORKSPACE/mafec/scripts/validacao
python3 valida_phi.py --pos 100 --neg 0   --ferramentas cbmc --timeout 120
python3 valida_phi.py --pos 0   --neg 100 --ferramentas cbmc --timeout 120
python3 valida_phi.py --alvos 203A,205B,219A,283A,293B,307A,337B --ferramentas cpachecker,uautomizer,cbmc --timeout 600
```

O `unreach.prp` desta pasta é a especificação usada pelo CPAchecker e pelo UAutomizer.

## 8. Resultados esperados

| Item | Valor |
|---|---|
| Pares com referência nativa (iguais / diferentes / sem referência) | 228 / 143 / 29 (371 com referência) |
| MAFEC com LLM e sem LLM | 368 acertos, FP 0, FN 0, 3 sem veredito (138, 139, 175); 29 sem referência |
| CPAchecker (120 s) | 12 acertos, 1 FN (par 292), 358 sem veredito |
| UAutomizer (120 s) | 1 acerto, 370 sem veredito |
| Pares alterados pela LLM | 22, todos sem referência (7 → `not_equivalent` e 15 → `inconclusive`) |
| Auditoria dos 148 `not_equivalent` | 145 confirmados externamente, 2 por inspeção (203, 219), 1 pendente (281) |
| CBMC sobre as φ | 35 de 35 certificadas (INIT e STEP) e 9 de 9 recusadas (STEP falso); 0 discordâncias |
| Funil (Claude) | 69 tentativas, 38 certificadas, 22 recusadas no G2 e 9 no G3 |
| Tempo do MAFEC com LLM | 6.532 s, incluindo 573 s do estágio de LLM; sem esse estágio: 5.959 s (mediana 4,6 s) |

SHA-256 dos resultados finais:
9122752d9bedb79ca24ecd98c970c7069bfae77ff4ccb70160a232e63075047f compara_400_final_tabela.csv
68bf4055307186db53ef1c5d557773ba49ddf7ffec508c6e8a025f734d0f1c29 mafec_llm_oficial_pares.csv
d5b393743a3aab29484cb5341dbe1241d01b9f1423d0aef0b371ecbf17589993 lote400_ub.csv


`lote400_ub.csv` é uma execução anterior da configuração sem LLM (16.861 s no total); os tempos de execuções distintas não são comparáveis. Conferência: `python3 scripts/validacao/reconfere_sem_llm.py`.

## 9. Limitações e pendências

- **Pares 138 e 139:** a consulta de UB aborta no ESBMC 8.6.0 (erro de tipo no Z3 e exceção de termo no Bitwuzla); ficam `not_proven`.
- **Par 281:** o UBSan acusa estouro de ponteiro no programa B, que o estágio de UB do MAFEC não apontou; pendente, com possível correção futura.
- **41 pares** com rótulo `not_equivalent` e observáveis iguais na execução nativa: o artigo reporta com e sem eles (371 e 330 pares).
- **Par 219, obrigação STEP:** confirmada apenas pelo CBMC (CPAchecker desconhecido, UAutomizer em limite de tempo).
- **Independência:** a revalidação independe do motor, não do harness; o CBMC tem independência apenas parcial em relação ao ESBMC.
- **Só o Claude** gerou φ revalidadas; o Gemini respondeu pouco (cota) e a OpenAI não respondeu.
- **Referência nativa:** gcc `-O0`, gcc `-O2` e clang `-O1` com `argc` igual a 1; 29 pares não terminam e ficam sem referência.
