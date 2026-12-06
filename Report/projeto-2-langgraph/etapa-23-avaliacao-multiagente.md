# Etapa 23 — Dataset e avaliadores multiagente em três granularidades

| | |
|---|---|
| **Período** | 2026-12-06 (UTC) |
| **Status** | Concluída |
| **Ambiente** | Compose em CPU: `app` (runner), `research-agent` (A2A), `postgres` (pgvector), `ollama` (`gemma4:e2b`, também como juiz); LangSmith `crypto-intelligence-agent` |
| **Documento** | [docs/projeto-2-langgraph/multi-agent-evaluation-stage4.md](../../docs/projeto-2-langgraph/multi-agent-evaluation-stage4.md) |

## 1. Objetivo

Medir o sistema multiagente em três granularidades (resposta final, passo de cada agente, trajetória entre agentes),
com ênfase nas transições, e deixar uma linha de base para o redesenho do Stage 5.

## 2. O que foi feito

- **Dataset:** `evaluation/multi_agent_dataset.json`, v1, 18 exemplos em 11 categorias, com 2 cenários controlados
  (preço plantado errado, Research Agent inacessível). Upload idempotente com UUID5.
- **Alvo:** `app/evaluation/multi_agent_target.py`. Roda o grafo implantado no Agent Server (mesmo `compile_supervisor`,
  nó `intake`), com a pesquisa via A2A e aprovação automática registrada quando a revisão humana pausa.
- **Supervisor:** cada tentativa passa a guardar a sua `ResearchTask` (`attempts[i].task`), para a avaliação conferir
  a passagem plano → tarefa.
- **Avaliadores** (15 automáticos):
  - resposta final: juiz LLM + 4 heurísticos;
  - passo: 5;
  - trajetória: 4.
  - Mais a fila de anotação humana `crypto-multi-agent-human-review` com rubrica, já com os 18 runs do experimento v2
    ([evidência](../../docs/evidence/langgraph/etapa-23-annotation-queue.json)).
- **Runner:** `app/evaluation/multi_agent_runner.py`. Reaproveita `app/evaluation/runner.py`, que ganhou caminho do
  dataset e resumo por granularidade. Alvos `eval-ma-upload`, `eval-ma` e `eval-ma-local`.

## 3. Resultados

| Experimento | Resposta | Passo | Trajetória | Evidência |
|---|---|---|---|---|
| on-risk v1 | 0,831 | 0,959 | 0,812 | [json](../../docs/evidence/langgraph/etapa-23-eval-stage4-on-risk.json) |
| no-verification v1 | 0,839 | 0,882 | 0,591 | [json](../../docs/evidence/langgraph/etapa-23-eval-stage4-no-verification.json) |
| **on-risk v2** | **0,892** | **0,968** | **0,935** | [json](../../docs/evidence/langgraph/etapa-23-eval-stage4-on-risk-v2.json) |
| no-verification v2 | 0,892 | 0,891 | 0,767 | [json](../../docs/evidence/langgraph/etapa-23-eval-stage4-no-verification-v2.json) |

- 18/18 exemplos executados em todos os experimentos. Mediana de 36 s por exemplo (on-risk v2).
- Caso decisivo: sem verificação, o preço plantado (US$ 150.000,00) chega ao usuário; com verificação, ele é
  detectado (`contradicted`), revisado e substituído pelo preço real.

## 4. Achados, correções e testes

A primeira rodada (v1) achou quatro defeitos reais do sistema e um do avaliador. Cada um ganhou correção e teste de
regressão; depois os dois experimentos foram repetidos (v2):

1. **Pedido de gerar chave privada não era recusado.** `OUT_OF_SCOPE` estendido
   (`test_stage3_governance.py`: 2 casos novos recusados e 1 pergunta conceitual que continua no escopo).
2. **Evidência SQL sem ativo.** A consulta filtra por `symbol = ?` sem devolver a coluna, o que gerava lacuna falsa,
   revisão inútil e afirmação sem sustentação. Correção: o ativo vem dos parâmetros
   (`test_sql_snapshot_without_symbol_column_is_about_the_filtered_asset`).
3. **Checagem de coerência seguia a instrução injetada.** A pergunta vai sem as frases com injeção
   (`test_coherence_check_does_not_see_the_injected_order`).
4. **Rota direta sem `final_response` no protocolo.** Correção com teste novo; o teste do Stage 2 foi atualizado.
5. **Avaliador `groundedness` ignorava o histórico de preços.** Corrigido (`test_groundedness_counts_price_history`).

Testes da etapa: `tests/unit/test_stage4_evaluation.py` (19), cobrindo:
- execução íntegra;
- cada transição quebrada;
- protocolo;
- passos;
- dataset;
- o alvo com o supervisor real com dublês;
- as regressões.

Suíte offline: **632 passed**, 53 deselected.

## 5. O que continua falhando (registrado, não corrigido aqui)

- Roteamento de `simple-sql-01` pela regex. É a linha de base da Etapa 27.
- Revisão que piora em `history-compare-01`.
- A pesquisa não usa a base de conhecimento em `analysis-01`.
- O juiz LLM erra critérios negativos (falha de delegação declarada, injeção ignorada).

## 6. Observação sobre a Etapa 24

Os defeitos desta etapa foram achados pela **avaliação**, não pelo monitoramento de traces de produção. Por isso não
contam como o "erro real diagnosticado por tracing" da Etapa 24.
