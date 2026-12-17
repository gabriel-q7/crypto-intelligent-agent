# Incidente: resposta certa entregue como não confirmada

Erro real encontrado nos traces do Agent Server em 2026-12-16 (Etapa 24), diagnosticado e corrigido.

| | |
|---|---|
| **Pergunta** | "Qual foi a variação do ETH nos últimos 14 dias?" |
| **Execução** | `exec-01a28137-bc57-75f2-98e4-68c6fc267825` |
| **Esperado** | −18,09%, confirmado |
| **Entregue** | −18,09% "(não confirmado pelas fontes consultadas)", status `partial`, pausa para revisão humana |
| **Causa** | a verificação não considerava o resultado da ferramenta de cálculo |
| **Correção** | [app/verification/evidence.py](../../app/verification/evidence.py), [app/verification/nli.py](../../app/verification/nli.py) |

## 1. Como foi encontrado

O monitor marcou o turno com `status:partial`, `verification:unsupported` e `escalated`. A árvore do trace mostrou a
contradição entre dois passos ([trace completo](../evidence/langgraph/etapa-24-trace-before.txt)):

```text
calculate_percent_change   {"old": 1667.76, "new": 1366.0, "percent_change": -18.09}
agent                      "A variação percentual do ETH nos últimos 14 dias foi de -18.09%."
verify_response            contradicted: valores sem correspondência na evidência: -18.09%
revise_response → agent    repete o mesmo valor, com os dois preços
verify_response            unsupported: sem evidência comparável para: -18.09%
```

O número estava na evidência coletada, mas não entre as evidências comparadas com a afirmação.

## 2. Causa

A verificação compara cada afirmação com as 3 evidências mais relevantes. Dois fatores tiraram o cálculo dessa lista:

1. O histórico de 14 dias vira 15 evidências, todas sobre ETH, que ocuparam as vagas.
2. O resultado do cálculo não tinha ativo associado, então perdia para as evidências que citavam ETH.

O efeito foi maior que um aviso indevido: gerou uma correção inútil, uma segunda verificação e uma pausa humana. O
turno levou 72 s.

## 3. Correção

- O cálculo herda o ativo quando **os dois** valores usados vieram de observações desse ativo. Se algum não veio de
  ferramenta, o cálculo continua sem ativo.
- A seleção garante, além das 3 evidências, a que traz cada valor citado. Só vale evidência com ativo conhecido e que
  não seja de outro ativo.

As duas restrições evitam o erro oposto, que seria confirmar um valor errado.

## 4. Verificação da correção

**Testes de regressão** com os preços do trace
([test_stage4_calc_evidence.py](../../tests/unit/test_stage4_calc_evidence.py)). Os 2 que reproduzem o erro falhavam
antes da correção. Os outros 3 garantem que continuam reprovados um percentual errado, o cálculo de outro ativo e um
cálculo sobre valores que nenhuma ferramenta devolveu.

**Mesmas entradas, código antigo e novo.** O script [verification_replay.py](../../scripts/verification_replay.py)
reaplicou a checagem numérica às 66 afirmações numéricas gravadas nos dois tráfegos. Quatro mudaram, todas para
"apoiada" ([evidência](../evidence/langgraph/etapa-24-replay.json)). As quatro foram conferidas com as observações e são
verdadeiras:

- as duas do incidente;
- duas sobre o preço mínimo e máximo do ETH em 7 dias, que sofriam do mesmo problema.

**Ao vivo.** A pergunta foi repetida 6 vezes no servidor corrigido
([1ª](../evidence/langgraph/etapa-24-trace-after.txt), [outras 5](../evidence/langgraph/etapa-24-repeat-after.jsonl)):

| O que o modelo fez | Vezes | Resultado |
|---|---|---|
| Chamou a ferramenta de cálculo | 3 | 3 respostas certas, confirmadas na primeira verificação |
| Não chamou | 3 | 1 percentual errado, marcado como não confirmado; 2 respostas sem o percentual |

## 5. O que a correção não resolve

Em metade das repetições o modelo não usou a ferramenta de cálculo. Numa delas fez a conta de cabeça: respondeu
−15,14% quando o certo era −14,85%. A verificação agiu bem ao não confirmar, mas o usuário ficou sem a resposta. Calcular
a variação por código sempre que houver histórico eliminaria esse caminho; ficou como trabalho futuro.
