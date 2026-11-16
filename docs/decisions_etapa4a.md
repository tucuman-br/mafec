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
