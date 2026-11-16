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
