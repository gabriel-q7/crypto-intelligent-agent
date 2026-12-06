# Etapa 22 — Instrumentação do sistema inteiro no LangSmith

| | |
|---|---|
| **Período** | 2026-12-06 (UTC) |
| **Status** | Concluída |
| **Ambiente** | Compose: `app` (API), `research-agent` (A2A, outro processo), `agent-server`, `postgres`, `ollama`; `RESEARCH_TRANSPORT=a2a`; projeto LangSmith `crypto-intelligence-agent` |
| **Versões** | langsmith 0.16.7 |

## 1. Objetivo

Rastrear o sistema multiagente de ponta a ponta. Até o Stage 3, cada pesquisa A2A virava um trace raiz separado, e
nada ligava o trace à execução nem à decisão humana.

## 2. Implementação

`app/observability/tracing.py` concentra as convenções:

- **Metadados e tags no grafo compilado** (`compile_supervisor` → `graph.with_config`):
  - `stage`, `environment` (`DEPLOYMENT_ENVIRONMENT`, validado: dev/test/staging/production);
  - `model`, `research_transport`, `hitl_mode`, `routing`, `verify`, `runtime` (`api` | `agent_server`);
  - tags `multi_agent`, `stage4`.
  - Valem para a API e para o Agent Server sem código duplicado.
- **Metadados do turno**: `execution_id` e a sessão em hash (`session_tag`, que passou a morar neste módulo; a Fase 5
  importa daqui).
- **`run_id` = `execution_id`**:
  - API: turno novo com `execution_id = exec-<uuid>` e `run_id` = esse UUID. As retomadas da revisão humana abrem
    runs novos com o mesmo `execution_id` nos metadados.
  - Agent Server: `execution_id = exec-<run_id da plataforma>`, que dá o mesmo resultado.
- **Tracing distribuído pelo A2A**:
  - cliente (`A2AResearchRunner`, `@traceable a2a.delegate_research`): os headers do run atual (`langsmith-trace`,
    `baggage`) vão em `Message.metadata["langsmith"]`;
  - servidor: `trace_parent` valida o valor, que vem de outro processo e por isso não é confiável:
    - `dotted_order` por regex, até 64 níveis e 4096 caracteres;
    - baggage só com chaves `langsmith-*` e caracteres seguros; qualquer item estranho descarta o baggage;
    - o projeto do chamador é descartado (o destino é o do servidor);
  - o run `research_agent.a2a_task` abre com `tracing_context(parent=...)` e metadados próprios
    (`runtime=research_agent`, `a2a_task_id`, `attempt`);
  - contexto inválido não rejeita a tarefa: fica registrado no monitor (`invalid_message`, `source=trace_context`) e
    o run nasce como raiz.
- **Feedback humano**:
  - o nó `human_review` envia cada decisão como feedback `human_review` ao run raiz do turno;
  - score: approve 1,0 / edit 0,5 / reject 0,0; `value` = ação; comentário até 500 caracteres;
  - revisor em hash, nunca o nome;
  - o envio é feito em thread de fundo e as falhas são só registradas em log. Sem tracing ligado nada sai.
  - Como fica no grafo, vale para a API e para o Agent Server.
  - `LANGSMITH_REVIEW_FEEDBACK=false` desliga.
- **`@traceable`** fora do LangChain: `a2a.delegate_research`, `a2a.fit_task`, `research_agent.a2a_task`.

## 3. Resultados (traces reais, 2026-12-06 UTC)

O script `scripts/langsmith_stage4_trace.py`:
1. roda um turno real (API, revisão aprovada com token de revisor) ou recebe um `execution_id`;
2. exporta todos os runs com aquele `execution_id`;
3. confere quatro propriedades.

| Caminho | Runs | Raiz = `execution_id` | Pesquisa remota no mesmo trace | Filha de `a2a.delegate_research` | Metadados do Stage 4 | Feedback `human_review` |
|---|---|---|---|---|---|---|
| API (`HITL_MODE=always` só para esta evidência) | 55 em 2 traces (turno + retomada) | sim | sim | sim | sim | score 1,0 `approve` |
| Agent Server (assistant `supervisor-always-review`) | 53 | sim | sim | sim | sim | score 1,0 `approve` |

Árvores exportadas: [API](../../docs/evidence/langgraph/etapa-22-trace-a2a-hitl.txt) e
[Agent Server](../../docs/evidence/langgraph/etapa-22-trace-agent-server.txt). Em ambas,
`research_agent.a2a_task → research_agent → researcher → ChatOllama/ferramentas` aparece com
`runtime=research_agent` dentro do trace do supervisor (`runtime=api` ou `runtime=agent_server`).

Depois da evidência, a API voltou para o padrão `HITL_MODE=on_risk`.

## 4. Erros encontrados e correções

1. **Verificação falsa no primeiro export.** O script pegava a primeira raiz `multi_agent_supervisor`, e na API há
   duas (turno e retomada da revisão). Correção: a raiz do turno é o run cujo id é o UUID do `execution_id`.
2. **Processo de origem errado nos runs remotos.** O baggage propaga os metadados do pai, então os runs do Research
   Agent apareciam com `runtime=api`. Correção: o servidor A2A grava `runtime=research_agent` nos seus metadados.

## 5. Testes

`tests/unit/test_stage4_tracing.py`, 18 testes offline. Cobrem:
- headers válidos e inválidos, baggage suspeito, projeto do chamador descartado;
- extração dos headers do run atual;
- leitura no servidor A2A;
- `run_id` a partir do `execution_id`;
- config do turno (run_id e sessão em hash);
- metadados do grafo compilado;
- ambiente inválido;
- feedback (cliente falso, desligado, falha do LangSmith);
- decisão do revisor no grafo enviando feedback.

Suíte offline: **610 passed**, 53 deselected.

## 6. Limitações

- A retomada da revisão na API abre outro trace (a ligação é o `execution_id` nos metadados). No Agent Server, os
  runs do turno ficaram num trace só.
- O avaliador LLM e o monitoramento ficam para as Etapas 23–24.
