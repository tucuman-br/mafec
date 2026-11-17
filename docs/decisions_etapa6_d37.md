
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
