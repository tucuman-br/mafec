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
