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
