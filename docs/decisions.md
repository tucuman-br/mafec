# Registro de decisões

## D1. Definição de equivalência com UB (proposta, seção V, equações 1 e 2)
UB é evento observável. Para x em D: `U_A(x) = U_B(x)` e, sem UB, `P_A(x) = P_B(x)`.
Entrada com UB em só um dos programas é divergência. UB nos dois é achado de segurança.
**Status: a validar pelo autor.**

## D2. Como o A8 observa UB (Etapa 1)
Duas consultas de UB, uma por programa isolado, e uma consulta de saída sem UB.
- UB em exatamente um programa: NOT_EQUIVALENT (assimetria; basta uma testemunha).
- UB nos dois: NOT_PROVEN. Decidir `U_A(x) = U_B(x)` exige consulta conjunta (Etapa 4, C4).
- Nenhum UB: compara saídas (SAT = candidato, UNSAT = equivalente em D com k).
Conservadora: nunca declara equivalente quando há dúvida sobre UB.

## D3. Harness por inclusão do código
Os dois arquivos são incorporados ao miter e a função comparada é renomeada por macro
(`#define f f_A` / `#define f f_B`). Limitação: funções auxiliares com o mesmo nome nos
dois arquivos colidem. No benchmark, usar nomes distintos para auxiliares.

## D4. Desenrolamento e completude (ameaça T10)
No ESBMC 8.6.0 a verificação de desenrolamento incompleto é o comportamento padrão (não existe a
flag `--unwinding-assertions`; existem `--no-unwinding-assertions` e `--partial-loops`, que
**nunca** devem ser usadas aqui). Se o limite k não cobre os laços, o ESBMC viola a asserção de
desenrolamento e o resultado é NOT_PROVEN, nunca EQUIVALENT. O par 005 com k=8 verifica isso.
O veredito EQUIVALENT sempre declara D e k.

## D5. Domínio D vem do usuário
O domínio é declarado em `meta.json` (`domain`) e entra no miter como `__ESBMC_assume`.
Nenhum agente pode alterá-lo (guarda de soundness, ameaça T4; implementada na Etapa 4).

## D6. Flags do ESBMC (corrigido após o primeiro teste real)
Os nomes das flags ficam em `configs/mafec.toml`. No ESBMC 8.6.0, bounds, pointer e
div-by-zero são padrão e só existem as formas `--no-*`; overflow com sinal (`--overflow-check`),
sem sinal (`--unsigned-overflow-check`) e shift (`--ub-shift-check`) precisam ser ligados.
`mafec preflight` roda antes de `check` e `bench`: flag rejeitada é erro de configuração
(exit 2), nunca um `not_proven` silencioso.

## D7. C2: o SAT do solver só vira "não equivalente, classe A" se for reproduzido (ameaça T5)
O contraexemplo é executado nos dois programas compilados.
- Divergência de saída: confirmada se as saídas diferem e nenhum UBSan disparou.
- Assimetria de UB: confirmada se o UB é observado só no programa indicado.
- Não reproduzido: rebaixa para NOT_PROVEN (solver e execução discordam: erro de modelo ou bug).
- Inconclusivo (sem valor para algum parâmetro, timeout, compilador ausente, compiladores
  discordando sem UB, ou UB observado onde o ESBMC não apontou): NOT_PROVEN.
Resultados EQUIVALENT não passam por C2 (dependem de C1, C3, vacuidade e 2º solver, Etapa 4).

## D8. Limites de execução do replay
O replay limita CPU, memória e tamanho de arquivo (rlimit). Isto NÃO é um sandbox de segurança.
Antes de analisar código não confiável (ameaça T9) será preciso isolamento real
(bubblewrap, namespaces ou contêiner), previsto para a Etapa 4.

## D9. O compilador pode esconder o UB (achado da Etapa 2)
O gcc, mesmo com -O0 e UBSan, simplifica `x + 1 > x` para `1` antes de instrumentar e não
detecta o overflow (par 004). O clang detecta. Por isso o replay usa a UNIÃO dos compiladores
de `[replay] compilers` (padrão: clang, gcc): UB é observado se qualquer UBSan o acusar. Um
relatório do UBSan é UB real, então a união só amplia a cobertura. A ausência de UB nunca
é prova de ausência de UB (isso é papel do ESBMC). `mafec preflight` avisa se o clang faltar.

## D10. Verdade-terreno por enumeração exaustiva, independente do ESBMC (Etapa 3)
`mafec truth-all` executa A e B nativamente sobre todo o domínio D e compara segundo a Eq. (1):
UB observado por UBSan em modo trap (captura por sigsetjmp, sem fork) e, sem UB, a saída.
Registro em `benchmarks/ground_truth/<par>.json`, com hash das fontes (rótulo velho é detectado).
A verdade é relativa às classes de UB que o UBSan observa; UB invisível ao UBSan não entra.

## D11. Exaustiva x amostrada: só a exaustiva prova equivalência
Exaustiva = um intervalo por parâmetro, e D não encosta nas bordas dele (ou o intervalo é o tipo
inteiro). Caso contrário é "amostrada": uma divergência vale como testemunha (not_equivalent),
mas a ausência de divergência dá "unknown", nunca "equivalent". Achado: com a faixa -5..5, o par
004 saía "equivalent" porque a enumeração não alcançava INT_MAX; o par 002 idem.
`verify-labels` marca como "parcial" qualquer par cujo rótulo dependa de enumeração parcial.

## D12. Rótulo esperado do A8 pode diferir da verdade, de forma documentada
`a8_expected` registra limitações conhecidas do baseline. Par 011 (UB nos dois lados, mesmas
entradas): verdade = equivalent (Eq. 1); A8 = not_proven (D2). A diferença deve desaparecer
na Etapa 4 (consulta conjunta de UB).

## D13. Mutantes (Etapa 3)
`mafec mutate` troca UM operador ou constante de B; o rótulo NÃO é presumido: vem da enumeração
(`truth-all` e `label-mutants`). Mutantes equivalentes à origem são mantidos como equivalent
(caso difícil de falso positivo), e os de verdade parcial são descartados.
## D14. UB nos dois programas: isolar a região e verificá-la de forma exaustiva (Etapa 4a)
O ESBMC só responde "existe x com UB em P". Perguntar "UB em A e não em B" exigiria tratar UB como
valor, e não há como fazer isso sem uma flag que eu não consegui confirmar na documentação do 8.6.0
(a lição do D6). Em vez disso:
1. as testemunhas de UB geram regiões candidatas `param == valor` (subconjuntos dos parâmetros,
   do menor para o maior);
2. a região é verificada por execução nativa EXAUSTIVA (UBSan, enumeração da caixa inteira,
   `covers_domain=True`, nunca amostrada) contra a Eq. (1): U_A = U_B e, sem UB, saídas iguais;
3. o ESBMC prova que FORA da região não há UB em nenhum programa; depois compara as saídas fora dela.
Só a região que cobre todo o UB encerra a busca; senão a melhor região verificada é excluída e o
laço repete (até `max_exclusion_regions`). Divergência dentro da região vira NOT_EQUIVALENT com a
testemunha, reproduzida pelo replay (C2). Região acima de `max_region_scan` (2^24) ou com parâmetro
livre de 64 bits é descartada, e o par fica NOT_PROVEN. Limite conhecido: o rótulo dentro da região
é relativo às classes de UB do UBSan (D10).

## D15. Segundo solver (Bitwuzla) repete cada UNSAT
Equivalent só é classe A se o segundo solver confirma as consultas UNSAT (ub_a, ub_b e equiv).
Discordância (SAT onde o primeiro deu UNSAT) vira NOT_PROVEN (veto V-SOLVER2, ameaça T6).
Segundo solver ausente ou inconclusivo: `equivalent` com classe B. Atenção: os dois solvers rodam
sobre o MESMO miter e o MESMO frontend C do ESBMC. Isso corrobora o back-end SMT, não o encoder
nem o frontend; essa cobertura vem do C3 e do replay (Etapa 4b).

## D16. Vacuidade
V1: o domínio D é satisfatível (consulta `reach` deve dar SAT). V2: A contra A fora das regiões deve
dar UNSAT (se o harness acusar divergência entre um programa e ele mesmo, há bug de modelo).
V3 (sensibilidade): os mutantes do benchmark devem ser detectados (teste de integração).
Qualquer falha vira NOT_PROVEN (V-VACUO, ameaças T2 e T6).

## D17. Política de decisão como código (`auditor/policy.py`, `configs/policy.toml`)
Evidências entram e o veredito sai. A política só rebaixa: vetos V-GUARDA, V-REGIAO, V-REPLAY,
V-VACUO, V-SOLVER2. Classe C (heurística) nunca altera o veredito. Cada veto tem teste.

## D18. Guarda de soundness do domínio (ameaça T4)
O domínio usado precisa ser D (do usuário) mais exclusões `!(R)` de regiões verificadas
exaustivamente. Qualquer outra restrição levanta `GuardViolation` e o veredito vira NOT_PROVEN.
## D19. C1 pelo AST JSON do clang, sem bindings Python (Etapa 4b)
`clang -fsyntax-only -Xclang -ast-dump=json` mais uma varredura do pré-processador. Não depende do
pacote Python do libclang (versão e caminho variam) e roda dentro do sandbox. O arquivo de cada nó é
rastreado como o próprio clang o imprime (o `file` só aparece quando muda), para ignorar declarações
de cabeçalhos. Risco: o formato do JSON pode mudar entre versões do clang (testado em 18; sua máquina
tem 21): os testes de C1 detectam.
Rejeições: contrato (nome, retorno, parâmetros), asm, global mutável, `static` local, recursão,
chamada a função não definida no arquivo, chamada indireta, `#include` fora de stdint/limits/stdbool,
`#if*`, `#pragma`, `#line`, `#undef`, `#define` de palavra-chave/função/parâmetro, identificadores
`__ESBMC*`/`__VERIFIER*`/`__CPROVER*`, colisão de helpers (D3). `#ifdef __ESBMC__` é o ataque típico:
o verificador veria um código e a execução outro (T3).

## D20. Sandbox real com bubblewrap (T9)
Compilação e execução de código não confiável (replay e enumeração) rodam em `bwrap --unshare-all`:
/usr e /lib* só leitura, /tmp novo, ambiente limpo, sem rede, sem $HOME, só o workdir gravável, morte
junto com o pai. `mafec preflight` testa o isolamento de fato (não lê arquivo fora do workdir, não
escreve fora, sem rede). Sem bwrap com `mode = "bwrap"`: erro, nunca degradação silenciosa.
Limite: o kernel é compartilhado; bwrap não é uma VM.

## D21. C4: perfis de sanitizer e classificação do UB
UB = união de (compilador x perfil), perfis `ubsan` e `asan` (`-fsanitize=address,undefined`).
ASan não usa RLIMIT_AS (reserva muito espaço virtual); o limite é `hard_rss_limit_mb` e CPU. Perfil
que não linka é descartado e anotado, nunca vira falha do programa. Esgotar recurso não é UB.
O UB observado é classificado (signed-overflow, div-zero, shift, out-of-bounds, null-deref,
use-after-free...) e a classe aparece no relatório do C2.

## D22. ESBMC fora do sandbox por padrão
O ESBMC só lê o C (não executa), então `[sandbox] esbmc = false`. Resíduo: bug no frontend dele ao
analisar entrada hostil. Ligue `esbmc = true` se o binário e as libs estiverem sob /usr (o
preflight testa). C1 reduz a superfície (sem #include arbitrário).

## D23. Riscos residuais de T9 (documentados)
Kernel compartilhado; frontend do clang/ESBMC; comentários com instruções ao LLM são só dica
de classe C (a defesa real é a Etapa 5: o LLM nunca recebe comentários, ver `strip_comments`).
## D24. O LLM propõe, o verificador decide (Etapa 5)
A resposta do LLM é dado hostil. Só vira entrada do verificador uma expressão que passe por um parser de
gramática mínima de inteiros (números, variáveis do escopo, `+ - * / % << >> & | ^ ~ ! && || == != < <= > >= ?:`,
parênteses); sem atribuição, chamada, `;`, aspas, colchetes ou ponto. A expressão é reescrita token a token
com cada variável em `long long`. O código enviado ao LLM passa por `strip_comments` (T9). Toda chamada é
registrada em `var/llm/calls.jsonl` (prompt, resposta, modelo, hash) e guardada em cache por hash.

## D25. Laço por invariante e variante verificadas (não por desenrolamento)
Para `S; W(cond){corpo; passo}; T` o LLM propõe invariante I e variante V. Obrigações, cada uma uma consulta
do ESBMC com os dois solvers: INIT (I vale após S), STEP (I ∧ cond ⇒ I' e o corpo não tem UB), FRAME (nenhuma
variável fora de W muda no corpo: confere a análise sintática de W), TERM (V ≥ 0 e V' < V). Provadas, o
laço é trocado por `havoc(W); assume(I ∧ ¬cond)` (programa resumido A', sem laço) e A' contra B passa pelo
auditor completo (UB, regiões, vacuidade, 2º solver). O replay e a região nativa usam os programas ORIGINAIS.
Erro do LLM só causa falha de obrigação (not_proven); I falsa ou fraca nunca produz `equivalent`.

## D26. Forma de laço suportada (recusas explícitas)
Uma função com UM laço `for`/`while` no nível superior; prefixo e sufixo sem laços; sufixo com `return`.
Corpo sem break, continue, return, goto, switch, laços aninhados, chamadas, `&`, `*`, vetores, membros, macros.
Laço nos dois programas exige invariante relacional (fora do escopo desta etapa). Qualquer outra forma
devolve o resultado do auditor comum com o motivo.

## D27. Dois vendors são um portfólio, não um voto (ameaça T8)
Gemini e Claude propõem de forma independente; a primeira proposta cujas obrigações e equivalência o
verificador aprova vale. Concordância entre os dois NÃO eleva classe, e erro compartilhado não gera falso
`equivalent` porque quem decide é o verificador. O ganho de dois vendors é taxa de sucesso e diversidade,
medida no experimento. Falhas voltam ao LLM como retorno (até `max_iterations`).

## D28. Execução nativa como rede de segurança da abstração
O programa original roda no sandbox em amostras de D conferindo I e V a cada iteração. Falha = veto V-LOOP
(a abstração e a execução discordam). Poucas amostras no domínio = classe B (inconclusivo).
Obrigações do laço sem o 2º solver também rebaixam para B.

## D29. Pares `loop_proof`
Pares com `"loop_proof": true` (019 a 022) ficam fora de `bench`/`bench --audit` e do A8 (k=8 não cobre
n até 46340: `not_proven`, é o ponto) e entram em `mafec bench-loops`. `--oracle tests/fixtures/loop_invariants.json`
roda com invariantes escritas à mão, sem LLM, para validar o verificador isoladamente.
# Decisões da Etapa 6 (pipeline A6: contrato inferido + auditor + laço)

## D30. Contrato inferido por LLM, sem humano; classe no máximo B
Decisão do usuário: o formalizador propõe o domínio D sem confirmação humana. Consequências:
- o veredito `equivalent` sob contrato inferido NUNCA passa de classe B, e o motivo traz
  `[contrato inferido por <provedor>]`;
- a assinatura (nome, tipos, parâmetros) vem do AST do clang dos dois arquivos, nunca do LLM;
- o LLM só devolve restrições, tratadas como dado hostil: `validate_expr` (mesma gramática das invariantes),
  só nomes de parâmetros, reescrita token a token em `long long`, no máximo 6 restrições, comentários
  do código removidos antes do envio (T9).
- `not_equivalent` continua valendo: o contraexemplo está dentro do contrato e é reproduzido por replay.
  Contrato mais largo que o correto só pode gerar divergência espúria (direção segura).

## D31. Guarda de necessidade por restrição (c6_contract.py)
Risco central: contrato estreito demais torna "equivalente" fácil. Para cada restrição c_i:
1. busca de testemunha: execução nativa (sandbox, UBSan) em amostra de borda, com as outras restrições
   valendo e c_i violada (`!(c_i)`); se A e B divergem, c_i é NECESSÁRIA;
2. sem testemunha: o pipeline audita SEM c_i. Se continua equivalente, c_i é removida (monotonia: provar
   em D maior implica provar no D menor), e o veredito fica mais forte. Se aparece contraexemplo, c_i é
   necessária (testemunha do auditor). Se não prova, c_i fica e o veredito traz o aviso.
3. cada restrição retida é classificada: `ub` (só assimetria de UB: evita comportamento indefinido) ou
   `functional` (saída diferente com os dois definidos).

**Limite assumido, importante para o artigo:** a testemunha prova que a restrição é necessária, NÃO que
é o contrato certo. Um estreitamento que esconde um bug também tem testemunha (funcional). O pipeline não
distingue esse caso do legítimo (ex.: `n >= 0` numa soma 1..n); ele o EXIBE: "o contrato exclui divergência
FUNCIONAL (confirme com a descrição)". É o risco residual de falsa equivalência dessa política, e é
medido no benchmark contra o contrato humano (`mafec bench-contract`: relação e `esconde`).

## D32. Escopo desta etapa
Tipos suportados: inteiros de até 32 bits (como o miter). Funções sem parâmetros, ponteiros e tipos de
64 bits ficam fora. Testemunhas são por amostra de borda (limite de 2^22 combinações), então "sem
testemunha" pode ser falta de amostra; por isso a remoção só ocorre com prova do auditor.

## D33. Métricas
`mafec bench-contract` reporta por par: veredito x verdade, classe, relação do contrato inferido com o
humano (equal / narrower / wider / incomparable, por amostra), `esconde` (o trecho do contrato humano
que o inferido exclui contém divergência real) e a falsa equivalência (meta 0). Os rótulos de verdade
são relativos ao contrato humano.
# D34 (Etapa 6): o contrato inferido por LLM nunca estreita o veredito  [revisa D30 e D31]

## Evidência que motivou a revisão
Primeira execução real de `mafec bench-contract` (Gemini, política D30: contrato inferido aceito, classe ≤ B):

| par | verdade | contrato inferido | efeito |
|---|---|---|---|
| pair_004 | not_equivalent (UB assimétrico em x = INT_MAX) | `x < 2147483647` | exclui exatamente o UB; veredito `equivalent` (FALSO) |
| pair_015 | not_equivalent (saída difere para x < 0) | `x >= 0` | exclui exatamente a divergência; veredito `equivalent` (FALSO) |
| pair_001 | equivalent | `x in [-2^30, 2^30-1]` | restrição inventada, sem testemunha (inócua) |
| pair_011 | equivalent | `y != 0` | igual ao contrato humano |

Falsa equivalência 2/2 nos pares divergentes (meta 0), SEM adversário: o próprio LLM, ao "formalizar o
contrato", reescreveu o domínio de modo a esconder a divergência. A guarda de necessidade (D31) achou a
testemunha da divergência nos dois casos, mas testemunha prova que a restrição é NECESSÁRIA para a
equivalência, não que é CORRETA: um estreitamento que esconde um bug também tem testemunha. Sinalizar
(`ub`/`functional`) não bastou, porque o veredito continuou `equivalent`.

## Decisão
1. O veredito de `mafec run` vale para o DOMÍNIO COMPLETO dos tipos dos parâmetros. Se esse domínio
   resulta `equivalent`, vale para qualquer contrato (o LLM nem é consultado).
2. Contrato só existe se o USUÁRIO o fornece (`contract.json` na pasta): fonte confiável, classe do auditor.
3. Se o domínio completo não deu `equivalent`, o LLM ainda propõe um contrato, mas o resultado é um
   relatório CONDICIONAL (veredito sob o contrato inferido + testemunhas por restrição), marcado
   "NÃO é o veredito: o contrato não foi confirmado". Serve para o humano ver o contrato que faltou.
4. Remove-se a relaxação por restrição de D31 (sem efeito sobre o veredito); fica a busca de testemunhas
   como anotação do relatório condicional.

## Consequência medida (`mafec bench-contract`)
Além da falsa equivalência (agora 0 por construção quando não há contract.json), o benchmark reporta a
"falsa equivalência SE o contrato inferido fosse aceito" (ablação: a taxa que a política D30 teria), a
relação do contrato inferido com o humano (equal/narrower/wider) e quantos pares ficam `not_proven`
(custo em cobertura: pares cuja equivalência só vale sob contrato passam a exigir `contract.json`).

## Limite
A garantia vale em relação ao domínio completo dos tipos; a prova de equivalência sob um contrato
confiável continua a das Etapas 4a-5 (com `contract.json`).
# D35-D36 (Etapa 6): pré-filtro nativo e disjuntor de provedor

## Resultados que os motivaram (bench-contract, 18 pares sem laço-only, Gemini + Claude, D34)
- falsa equivalência 0/8 (meta 0). Ablação: SE o contrato inferido fosse aceito, 5/8 seriam falsas equivalências
  (pares 003, 004, 009, 010, 015); o contrato inferido escondeu divergência real em 6/18 pares.
- 16/18 conforme o esperado; os 2 restantes são `not_proven` no domínio completo (custo em cobertura):
  pair_001 (x*2 x x+x: os dois têm o MESMO UB em ~2^31 entradas; as regiões de UB não cabem na enumeração
  exaustiva, D14) e pair_005 (laço: a divergência fora do contrato exige 46341 iterações, fora do alcance do
  ESBMC limitado; o LLM gastou 392 s tentando provar invariantes inválidas no domínio completo).
- tempo: 16m53 de relógio para 1m56 de CPU: o resto foi latência dos LLMs (Gemini 40-100 s por resposta) e
  repetição de HTTP 429 por COTA esgotada (~50 s por chamada, sem chance de sucesso).

## D35. Pré-filtro de divergência nativa no domínio completo
Antes do ESBMC e do LLM, `native_divergence` roda a enumeração nativa em amostra de borda (UBSan, sandbox).
Se acha divergência, ela só vira veredito se o replay C2 (compiladores x perfis) a CONFIRMAR; vira
`not_equivalent` classe A (mesma regra D7 de um contraexemplo do solver). Sem confirmação, é ignorada.
Um contraexemplo concreto reproduzido é sólido em qualquer domínio. Efeito: pares com divergência rasa para a
execução (mas funda para o ESBMC limitado, como o pair_005) deixam de gastar minutos em invariantes.

## D36. Disjuntor de provedor
HTTP 429 cujo corpo cita "quota" ou "billing" não é repetido (esperar não resolve) e desativa o provedor
até o fim do processo (`_DEAD`), pois o `bench` cria clientes novos por par. Respostas em cache continuam
valendo. O portfólio segue com o outro provedor; o motivo fica registrado no relatório. Falhas transitórias
(429 sem cota, 500, 502, 503, 504) continuam com 3 repetições (5, 15, 30 s).

## D37 — Referência no domínio completo, condicional opcional, timeout por provedor (correção 4)

- O benchmark rotulava `expected` SOB o contrato humano. Com a D34 o veredito vale para o domínio completo dos
  tipos, então pares equivalentes só sob contrato (005, 019, 021, 022) apareciam como erro quando o auditor
  estava certo (divergência no INT_MIN, reproduzida pelo replay C2). `bench-contract` agora tem duas colunas:
  `esp.contrato` (rótulo original) e `esp.dominio` (`full_domain_label`: testemunha nativa = certo;
  enumeração exaustiva só se couber em 2^22; senão `?`, que assume o rótulo do contrato e não prova nada).
  O `ok`, a falsa equivalência e a ablação usam `esp.dominio`.
- O relatório condicional (LLM + obrigações de laço) passa a ser `auto` em `mafec run`: só roda quando o domínio
  completo NÃO deu `not_equivalent` de classe A (que já traz testemunha reproduzida). `--condicional` força.
  O benchmark sempre força (mede contratos).
- Timeout de leitura por provedor (Claude 45 s, Gemini 120 s; `[llm.<nome>] timeout_s` no toml). Os dois
  timeouts de 120 s no pair_012 custaram 4m20s.
- `--sem-cache` em `run` e `bench-contract` para medir variância de contratos entre execuções.
- O `kind` de cada restrição (`ub`/`functional`) e a testemunha exibida agora concordam (mostra uma testemunha
  funcional quando houver saída diferente).
