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
