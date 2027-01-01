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

Copie `.env.example` para `.env` e preencha as chaves dos provedores (nomes em `.env.example` e `configs/mafec.toml`). O `.env` nunca deve ser versionado. A execução oficial do agente de divergência usou o Claude (`claude-sonnet-5-5`) e o Gemini (`gemini-3.6-flash`); a GPT-6 Luna (`gpt-6-luna`). Cada chamada é registrada em `var/llm_oficial/calls.jsonl` (campos: `cached, model, prompt, provider, response, sha256, system, tokens_in, tokens_out, ts`). Respostas repetidas vêm de cache e não contam como chamadas reais (execução oficial: Claude 56 reais e 82 de cache; Gemini 7 reais e 8 de cache). Como as respostas das LLMs variam, uma nova execução pode certificar pares diferentes; `--sem-cache` força novas chamadas.

## 5. Etapas do MAFEC

Execute a partir de `$MAFEC_WORKSPACE/equibench`; `S=$MAFEC_WORKSPACE/mafec/scripts`.

**5.1 MAFEC sem LLM (modo programa inteiro, com estágio de UB).**

```bash
python $S/mafec_batch.py DCE_0000.parquet --rt csmith_rt/runtime --gen csmith_gen \
    --workdir lote_mafec400_v2 --csv lote400_ub.csv --ub --timeout-nat 120 --mem-esbmc 2000 -j 1 --retomar
```

**5.2 Certificado de divergência (a LLM propõe φ; o ESBMC prova).** Saídas esperadas pelos validadores: `lote_phi_oficial.csv` e `lote_mafec400_v2/phi_oficial/`.

```bash
python $S/mafec_phi.py --workdir lote_mafec400_v2 --csv lote400_ub.csv --rt csmith_rt/runtime --gen csmith_gen \
    --modelos claude,gemini,openai --modo portfolio --out lote_phi_oficial.csv --out-dir lote_mafec400_v2/phi_oficial --retomar
```

**5.3 Consolidação** (MAFEC com LLM; gera `mafec_llm_oficial_pares.csv` e `mafec_llm_oficial_modelos.csv`). O tempo por par com LLM é `tempo_s` da base mais o tempo das execuções de φ; `tempo_llm_s` informa a parcela da LLM.

```bash
python $S/mafec_consolida.py --lote lote400_mafec_final.csv --rodadas lote_phi_oficial.csv \
    --calls $MAFEC_WORKSPACE/mafec/var/llm_oficial/calls.jsonl --saida mafec_llm_oficial
```

A base é `lote400_mafec_final.csv` (execução sem LLM de 10/12; a soma de `tempo_s` é 5.959,1 s, igual à soma de `tempo_s − tempo_llm_s` do arquivo consolidado). Com esse arquivo, a consolidação reproduz byte a byte `mafec_llm_oficial_pares.csv` e `mafec_llm_oficial_modelos.csv` (conferido em 2026-12-28 com `--saida /tmp/teste` e `cmp` sobre os dois arquivos gerados). A execução do 5.1, que grava `lote400_ub.csv`, dá os mesmos vereditos e classes, mas outro tempo total (16.860,9 s, com outro grau de paralelismo); por isso não serve de base para os tempos. O comando exato que gerou `lote400_mafec_final.csv` não ficou registrado no histórico do shell: a conferência acima garante a consolidação, não a repetição dessa execução.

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

**Revalidação adicional das φ: SeaHorn, KLEE e execução nativa do INIT.** Complementa a revalidação acima com três verificações independentes do ESBMC sobre os mesmos harness (tentativas do Claude: 35 φ certificadas e 9 recusadas). Nenhuma é etapa do MAFEC; são scripts externos que não importam o `mafec`.

| Script | Obrigação | Ferramenta |
|---|---|---|
| `valida_phi.py --ferramentas seahorn` | INIT e STEP | SeaHorn (CHC), em contêiner Docker |
| `klee/klee_lote.py` (com `roda_klee.sh` e `prelude_klee.c`) | STEP | KLEE (execução simbólica sobre LLVM) |
| `valida_init_nativo.py` | INIT | execução nativa (gcc -O0 -m64) |
| `valida_vacuidade.py` | vacuidade (`base_vac.c`) | CBMC e KLEE |
| `seahorn/seahorn_bv_check.sh` | configuração | verifica a bit-precisão do SeaHorn |
| `consolida_validacao_phi.py` | todas | gera `results/equibench/valida_phi.csv` (consolidado), `valida_phi_step_comparativo.csv` e `valida_phi_resumo.txt` (com `--modelo`, os mesmos nomes com sufixo `_<modelo>`) |

*SeaHorn.* Commit `d16f4261fb37557e447256005a810fad2e3663bc` (2026-06-24), imagem Docker local `seahorn-builder:latest` (ID `f046b6cb3c09`, criada em 2026-06-26). Chamada: `sea pf -m64 --bv-chc`, com `timeout 150` dentro do contêiner. O padrão do SeaHorn não é bit-preciso (0 ocorrências de `BitVec` no SMT-LIB gerado); `--bv-chc` o torna, e `-m64` fixa a largura em 64 bits, que o harness exige (`-m` só funciona com o valor colado, `-m64`). O usuário precisa estar no grupo `docker` (`sudo usermod -aG docker $USER` e reiniciar o WSL), porque `valida_phi.py` executa as ferramentas em nova sessão, sem terminal, e o `sudo` não consegue pedir senha. Um erro de `docker` ou `sudo` interrompe a execução em vez de gravar linhas `ERRO`.

```bash
cd $MAFEC_WORKSPACE/mafec/scripts/validacao
python3 valida_phi.py --pos 100 --neg 0   --ferramentas seahorn --timeout 150
python3 valida_phi.py --pos 0   --neg 100 --ferramentas seahorn --timeout 150
python3 valida_phi.py --teste --ferramentas seahorn      # teste de fumaça: dois harness de controle (TRUE e FALSE esperados)
bash seahorn/seahorn_bv_check.sh                          # esperado: padrão 0 BitVec; --bv-chc com BitVec 32 (-m32) e BitVec 64 (-m64)
```

*KLEE.* Imagem Docker `klee/klee:latest` (ID `6c9e7276b9dd`): KLEE 3.2 (revisão `92ee8201a050184aacaaeef645ade491f5c93c41`), clang 16.0.6, solver STP. O harness STEP aleatoriza o estado só por `nondet_long`/`nondet_ulong`; `prelude_klee.c`, acrescentado ao `.i` do harness, define essas funções com `klee_make_symbolic`, `__VERIFIER_assume` com `klee_assume` e `__VERIFIER_error` com `klee_report_error`. Um `assume` de argumento concreto 0 (terminador do harness após a asserção) encerra o caminho com `exit(0)`, contado como caminho completo. Veredito: `phi violada` é FALSE; sem erro, sem parada por tempo ou memória e com pelo menos um caminho completo é TRUE; qualquer outro caso é INCONCLUSIVO.

```bash
mkdir -p ~/caicsc/compara/valida/klee && cp $MAFEC_WORKSPACE/mafec/scripts/validacao/klee/* ~/caicsc/compara/valida/klee/
cd ~/caicsc/compara/valida/klee && python3 klee_lote.py   # grava klee_step.csv; leva cerca de 2 min
```

*Ordem e ambiente.* Os scripts de revalidação leem e gravam em `$CMP` (padrão `~/caicsc/compara`; resultados em `$CMP/valida`) e, a vacuidade, também em `$EQB` (padrão `~/caicsc/equibench`); com outro diretório de trabalho, exporte `CMP` e `EQB` antes de rodar. Ordem: `valida_phi.py` (gera as traduções dos harness em `valida/phi/`), `valida_init_nativo.py` (usa as traduções do SeaHorn), KLEE (cópia e `klee_lote.py`, acima), `valida_vacuidade.py` (usa o `roda_klee.sh` da pasta do KLEE) e, por último, `consolida_validacao_phi.py`. Comandos, a partir da raiz do repositório:

```bash
cd $MAFEC_WORKSPACE/mafec
python3 scripts/validacao/valida_init_nativo.py
python3 scripts/validacao/valida_vacuidade.py          # --so-controles roda apenas os controles
python3 scripts/validacao/consolida_validacao_phi.py   # consolida CBMC, CPAchecker, UAutomizer, SeaHorn, KLEE e INIT nativo
```

*INIT nativo.* O harness INIT é determinístico (`nondet_*` são declaradas e nunca chamadas) e termina em `assert(φ); assume(0)`. Compilado com gcc -O0 -m64, `ASSUME_FALSO` impresso significa que a asserção foi avaliada e valeu antes do `assume(0)` terminador. Comando: `python3 scripts/validacao/valida_init_nativo.py`.

*Vacuidade.* O ESBMC verifica a vacuidade com o harness `base_vac.c`: depois do `assume(φ)` vem `assert(0,"vacuo")`, alcançável se, e somente se, a φ é satisfazível. `valida_vacuidade.py` reaproveita esse arquivo, acrescenta `assume(0)` logo depois da asserção (para que nada adiante influencie o veredito) e o executa no CBMC (`--unwind 2000`) e no KLEE. `FALSE` significa asserção alcançável (φ não vazia, o esperado) e `TRUE`, inalcançável (φ vazia). Três controles, com a φ trocada por `0`, devem dar `TRUE`. Um caminho completo no KLEE do STEP não demonstra, por si só, que a φ seja satisfazível (os ramos "φ falsa" também terminam em `exit(0)`); por isso a não vacuidade é verificada à parte. Comando: `python3 scripts/validacao/valida_vacuidade.py`; resultados em `results/equibench/vacuidade.csv`.

*Resultados esperados.* INIT nativo: 44 de 44 `INIT_VALE`. Vacuidade: `FALSE` nas 44 tentativas em CBMC e em KLEE, e `TRUE` nos 3 controles. KLEE: 35 `TRUE` nas φ certificadas e 9 `FALSE` nas recusadas, sem discordância do ESBMC. CBMC também decide os 44 STEP sem discordância. SeaHorn: 29 concordâncias, 12 `TIMEOUT` e 3 contradições (98A t1, 99A t1, 241B t1, todas em φ certificadas), identificadas como falsos alarmes: 98A e 99A foram confirmadas por CPAchecker, UAutomizer e KLEE, e 241B pelo KLEE (CPAchecker e UAutomizer esgotaram 600 s); os 6 `FALSE` do SeaHorn no INIT são refutados pela execução nativa. CPAchecker e UAutomizer rodaram em 16 dos 44 harness e não contradisseram o ESBMC onde decidiram.

*Limitações.* Todas as ferramentas verificam o mesmo harness: a independência é de motor, não de harness. O solver bitwuzla não é reproduzido nessas ferramentas; a vacuidade foi reproduzida em CBMC e KLEE (`valida_vacuidade.py`), mas não em SeaHorn, CPAchecker e UAutomizer. O CBMC é da mesma família BMC do ESBMC; a independência de família vem do KLEE. O KLEE padrão não suporta ponto flutuante, e sua semântica de comportamento indefinido pode divergir da do ESBMC; só cobre o STEP, e o seu tempo vale para corpos com poucos caminhos (1 a 50 neste conjunto). O SeaHorn abstrai a memória e produz falsos alarmes.

*Outro modelo de LLM (`--modelo`).* `valida_phi.py`, `valida_init_nativo.py`, `klee/klee_lote.py`, `valida_vacuidade.py` e `consolida_validacao_phi.py` aceitam `--modelo <nome>` (padrão `claude`). Para qualquer outro modelo, entradas e saídas ganham o sufixo `_<modelo>`: `valida_phi_<modelo>.csv`, `init_nativo_<modelo>.csv`, `klee/klee_step_<modelo>.csv`, `vacuidade_<modelo>.csv` (todos em `$CMP/valida`) e `results/equibench/valida_phi{,_step_comparativo,_resumo}_<modelo>.*`; o conjunto do Claude, portanto, nunca é sobrescrito, e com o padrão os nomes e os resultados são os de antes (verificado em 2026-12-28: consolidação, KLEE em lote e INIT nativo reproduzidos sem diferença). A seleção do `valida_phi.py` toma as tentativas certificadas em que o modelo é o vencedor (coluna `vencedor` de `lote_phi_oficial.csv`) e exige que a φ do CSV apareça nos dois harness; com `--alvos`, roda todos os positivos dos pares/lados indicados, sem amostrar. Na vacuidade, o controle (φ trocada por `0`) de um modelo diferente de `claude` é a primeira tag. Exemplo, as 3 φ vencedoras do Gemini (programas 50A, 50B e 51A: `50A_gemini_t1`, `50B_gemini_t2`, `51A_gemini_t1`), a partir da raiz do repositório:

```bash
python3 scripts/validacao/valida_phi.py --modelo gemini --alvos 50A,50B,51A --ferramentas cbmc,seahorn --timeout 150
python3 scripts/validacao/valida_phi.py --modelo gemini --alvos 50A,50B,51A --ferramentas cpachecker,uautomizer --timeout 120
python3 scripts/validacao/valida_init_nativo.py --modelo gemini
python3 scripts/validacao/klee/klee_lote.py --modelo gemini
python3 scripts/validacao/valida_vacuidade.py --modelo gemini
python3 scripts/validacao/consolida_validacao_phi.py --modelo gemini
```

*Resultados esperados (Gemini).* INIT: `TRUE` em CBMC, CPAchecker, UAutomizer e SeaHorn, e `INIT_VALE` nos 3 na execução nativa. STEP: `TRUE` no CBMC e no KLEE (50 caminhos completos em cada programa); `TIMEOUT` (sem decisão) no SeaHorn (150 s), no CPAchecker e no UAutomizer (120 s). Vacuidade: `FALSE` nos 3 em CBMC e KLEE, e `TRUE` no controle. Nenhuma contradição com o ESBMC. Limites: o STEP dessas φ repousa em CBMC e KLEE, e as rejeições do Gemini em G3 (por exemplo, a do programa 51B) não foram revalidadas. Saídas de referência versionadas em `results/equibench/` (`valida_phi_gemini.csv`, `valida_phi_step_comparativo_gemini.csv`, `valida_phi_resumo_gemini.txt`, `init_nativo_gemini.csv`, `klee_step_gemini.csv`, `vacuidade_gemini.csv`).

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
- **Só o Claude** gerou φ revalidadas; o Gemini respondeu pouco (cota) e GPT não foi acionado.
- **Referência nativa:** gcc `-O0`, gcc `-O2` e clang `-O1` com `argc` igual a 1; 29 pares não terminam e ficam sem referência.

## 10. Variações de execução (modo função e programa inteiro; com e sem LLM; validador interno)

As flags de cada comando estão em `docs/AJUDA.md` (gerado por `bash scripts/gera_ajuda.sh` a partir do `--help` real). Convenções
desta seção: o modo função roda da raiz do repositório (`cd ~/caicsc/mafec`, comando `.venv/bin/mafec`); o programa inteiro roda a partir de
`~/caicsc/equibench`, com `PY=~/caicsc/mafec/.venv/bin/python` e `S=~/caicsc/mafec/scripts`. As chaves das LLMs ficam só em `.env`
(seção 4); nada de chave em comando, log ou repositório.

**Regra de reprodução.** Cada rodada usa nomes novos de `--out`, `--out-dir` e `--llm-dir`; nunca se sobrescreve dado já coletado. Para
reaproveitar respostas de LLM já obtidas, copie o cache para um diretório novo (`cp -r var/llm_oficial var/llm_NOVO`) e passe `--llm-dir var/llm_NOVO`.

### 10.1 O que o validador interno é, e como se liga

O validador interno (z3 sobre o IR LLVM do próprio programa) é um portão adicional que **só pode reprovar** (`INVALIDA`). `VALIDA` não
certifica nada, e `NAO_DECIDIDO`, timeout ou erro nunca reprovam; quem decide continua sendo o ESBMC (z3 e bitwuzla) mais a execução nativa.
Modos, iguais nos dois lados do MAFEC (padrão `off`):

| Modo | Efeito |
|---|---|
| `off` | não executa o validador |
| `sombra` | executa e registra o veredito; não altera nenhuma decisão |
| `ativo` | `INVALIDA` reprova a proposta e o contraexemplo volta à LLM como feedback |

O validador precisa de um Python com `z3` (o `.venv` do repositório). Para outro interpretador: `export MAFEC_VALIDADOR_PY=/caminho/python`.

### 10.2 Programa inteiro (certificado de divergência; φ proposta pela LLM)

Sem LLM (etapas determinísticas; a etapa 5.1 é o ponto de partida de qualquer rodada com LLM):

```bash
cd ~/caicsc/equibench; PY=~/caicsc/mafec/.venv/bin/python; S=~/caicsc/mafec/scripts
$PY $S/mafec_batch.py DCE_0000.parquet --rt csmith_rt/runtime --gen csmith_gen \
    --workdir lote_mafec400_v2 --csv lote400_ub.csv --ub --timeout-nat 120 --mem-esbmc 2000 -j 1 --retomar
# teste rápido: acrescente  --pairs 203,218  e use --workdir/--csv novos
```

Com LLM, sem o validador (a receita oficial da seção 5.2; `--validador` padrão é `off`):

```bash
$PY $S/mafec_phi.py --workdir lote_mafec400_v2 --csv lote400_ub.csv --rt csmith_rt/runtime --gen csmith_gen \
    --modelos claude,gemini,openai --modo portfolio --validador off \
    --out lote_phi_NOVO.csv --out-dir lote_mafec400_v2/phi_NOVO --llm-dir var/llm_NOVO --retomar
```

Com o validador em sombra ou ativo: a mesma linha com `--validador sombra` ou `--validador ativo`. Opções úteis:
`--validador-python` (python com z3), `--validador-timeout` (s por proposta; estourar vira `NAO_DECIDIDO`),
`--max-chamadas claude=40,gemini=30,openai=40` (teto de chamadas **reais** por modelo; o teto é checado antes do cache),
`--pairs 203,218,240` (subconjunto) e `--dry-run` (só a triagem, sem LLM). O validador grava um `validador.json` por tentativa dentro do `--out-dir`.

Consolidação (seção 5.3) e comparação entre rodadas:

```bash
$PY $S/mafec_consolida.py --lote lote400_mafec_final.csv --rodadas lote_phi_NOVO.csv \
    --calls var/llm_NOVO/calls.jsonl --saida mafec_llm_NOVO
$PY $S/validacao/phi_ir/compara_ativo_oficial.py --a lote_phi_NOVO.csv --b lote_phi_oficial.csv --saida comparacao_NOVO.csv
```

Conferência independente dos vetos do validador com o ESBMC (por tentativa):
`python3 $S/validacao/phi_ir/esbmc_tentativa.py <pasta da tentativa>... --cflags="-I<rt> -I<gen>"`.

### 10.3 Modo função (invariante de laço proposta por LLM ou por mineração)

Sem LLM, sem validador (verdade contra o auditor; as classes A/B contam o número de solvers que concordaram):

```bash
cd ~/caicsc/mafec
.venv/bin/mafec preflight                  # confere flags do ESBMC e o replay (UBSan)
.venv/bin/mafec bench                      # A8 + C2 sobre o benchmark
.venv/bin/mafec bench --audit              # auditor completo
.venv/bin/mafec bench-loops --modo mined   # pares com laço, invariantes mineradas por traços (sem LLM)
.venv/bin/mafec bench-loops --oracle tests/fixtures/loop_invariants.json   # invariantes de referência (valida o verificador)
```

Com LLM (chaves em `.env`):

```bash
.venv/bin/mafec bench-baselines --which A6 --providers claude --out resultado_A6_NOVO.json   # MAFEC (A6) contra o rótulo do domínio completo
.venv/bin/mafec bench-loops --modo llm --providers claude          # laço: a LLM propõe I e V
.venv/bin/mafec loopcheck benchmarks/pairs/pair_019 --modo hybrid --providers claude
```

Validador interno de invariantes (modo função): `--inv-validador off|sombra|ativo` nos comandos `loopcheck` e `bench-loops`. Sem a opção
vale `[loop] inv_validador` de `configs/mafec.toml` (padrão `off`), que também governa o A6 e demais fluxos que chamam a prova de laço;
`inv_validador_timeout_s` (padrão 20) limita cada obrigação. O validador julga os mesmos programas de obrigação que o ESBMC recebe
(`obl_INIT.c`, `obl_STEP.c`, `obl_TERM.c`) e grava `validador_obl_*.json` ao lado deles.

```bash
.venv/bin/mafec loopcheck benchmarks/pairs/pair_020 --modo mined --inv-validador sombra
.venv/bin/mafec loopcheck benchmarks/pairs/pair_020 --oracle <json {par: {invariant, variant}}> --inv-validador ativo   # invariante proposta à mão
```

### 10.4 Validador isolado e testes

```bash
cd ~/caicsc/mafec
.venv/bin/python scripts/validacao/phi_ir/inv_ir.py <obl_INIT.c> <obl_STEP.c> <obl_TERM.c>          # veredito por obrigação
.venv/bin/python scripts/validacao/phi_ir/mutacao_inv.py --pairs pair_019,pair_020,pair_021,pair_022 \
    --out-dir ~/caicsc/compara/valida/inv/mutNOVO --max-mut 12 --timeout 30                        # concordância com o ESBMC por mutação (--dry lista os mutantes)
.venv/bin/python -m pytest tests/unit -q                                                             # testes unitários
.venv/bin/python -m pytest tests/integration -q                                                      # integração (cerca de 10 min)
```

Matriz de variações cobertas:

| Escopo | LLM | Validador | Comando |
|---|---|---|---|
| Programa inteiro | não | não se aplica | `mafec_batch.py` (10.2) |
| Programa inteiro | sim | `off` / `sombra` / `ativo` | `mafec_phi.py --validador ...` (10.2) |
| Função | não | não se aplica ao `bench` | `mafec bench`, `mafec bench --audit` (10.3) |
| Função | não (mineração/oráculo) | `off` / `sombra` / `ativo` | `bench-loops --modo mined`, `loopcheck --inv-validador ...` (10.3) |
| Função | sim | `off` / `sombra` / `ativo` | `bench-baselines --which A6`, `bench-loops --modo llm`, `loopcheck --modo llm\|hybrid` (10.3) |

### 10.5 Resultados de referência (verificações de 30 e 31/12/2026)

- Função, sem LLM: `mafec bench` 18/18, falsa equivalência 0/8; `mafec bench --audit` 18/18, falsa equivalência 0/8, `equivalent` em classe A: 10, em B: 0.
- Função, com LLM (`bench-baselines --which A6 --providers claude`): 17/18; falsa equivalência 0/9; o par 001 fica `not_proven`.
- Função, mineração: `loopcheck pair_019 --modo mined` dá `equivalent` (A); `pair_020`, `not_equivalent` (A).
- Programa inteiro, sem LLM, pares 203 e 218: ambos `not_proven` (UB sem resposta); com LLM (respostas em cache) e validador `off`: 3 de 3 programas certificados.

## 11. Arquitetura: portões e fluxos

Princípio: a LLM só **propõe**; quem **decide** é o ESBMC (z3 e bitwuzla) junto com a execução nativa. O validador interno só pode **reprovar**.

**Programa inteiro (certificado de divergência).** Para cada programa com UB sem resposta do ESBMC, a LLM propõe uma pré-condição φ
(conjunto recorrente) na entrada de um laço; a proposta passa por portões em sequência:

```text
G0  φ pura, JSON válido, havoc_extra            (sintático)
G1  o harness compila
GV  validador interno de φ (z3 sobre o IR)       só INVALIDA reprova; em modo ativo o contraexemplo volta à LLM
G2  gate nativo (1M de estados; UBSan e ASan)    φ violada em execução real => reprova
G3  ESBMC INIT/STEP (z3 e bitwuzla) + vacuidade  decide o certificado
```

O GV entra entre G1 e G2 (`certificar`, em `mafec_div.py`; estágio `GV` em `mafec_phi.py`).

**Modo função (invariante de laço).** Para um par em que um dos lados tem laço e o auditor comum não decide, a LLM (ou a mineração por
traços) propõe a invariante I e a variante V:

```text
auditor comum (k pequeno)             se decidir, encerra
proposta (I, V)                       LLM, mineração ou híbrido
portão dinâmico (execução nativa)     enfraquece I (descarta conjuntos refutados); rejeita V que não decresce
validador interno de invariantes      por obrigação, antes do ESBMC; só INVALIDA reprova (modo ativo)
ESBMC: INIT, STEP (com FRAME), TERM   z3 e bitwuzla; sem desenrolar o laço
verificação dinâmica                  execução nativa conferindo I e V a cada iteração
programa resumido  havoc(W); assume(I && !cond)  contra o outro lado, pelo auditor completo
```

O validador de invariantes lê os mesmos `obl_*.c` que o ESBMC, compila para IR, executa simbolicamente sem laço e decide com z3
(`scripts/validacao/phi_ir/inv_ir.py`; adaptador `src/mafec/auditor/invval.py`, que roda em subprocesso: um erro ou a falta do z3
nunca derruba a rodada).

### Evidências do validador (medidas, não estimativas)

- φ (programa inteiro): 73 tentativas no lote `ativo3`: 39 `VALIDA`, 28 `INVALIDA`, 6 `NAO_DECIDIDO`; os 28 vetos foram confirmados pelo ESBMC
  (28 de 28; 31 de 31 contando as rodadas anteriores), 0 falsos vetos. Entre as 38 tentativas certificadas, nenhuma `INVALIDA` (35 `VALIDA`, 3 `NAO_DECIDIDO`).
  Não houve ganho de tempo relevante (ESBMC nos 28 vetados: 56 s; validador nas 73 tentativas: 48 s); o valor é a validação independente e o feedback.
- Invariantes (modo função): 156 comparações por obrigação em 4 pares com laço (mutação de invariantes mineradas), com 129 concordâncias
  (102 `VALIDA` com `proved`; 27 `INVALIDA` confirmadas pelo ESBMC), 27 indeterminadas por estouro de tempo do z3 (24 no `pair_022`, de aritmética não linear de 64 bits),
  0 falsos vetos e 0 lacunas. O validador não poupa tempo do ESBMC (as falhas saem em tempo quase zero no ESBMC); no modo `ativo` só altera o texto do feedback.
- Limitações: `NAO_DECIDIDO` para saídas em laço externo (φ), aritmética não linear de 64 bits (invariantes), e construções fora do subconjunto do IR; nesses casos o ESBMC decide sozinho.
