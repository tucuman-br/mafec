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
