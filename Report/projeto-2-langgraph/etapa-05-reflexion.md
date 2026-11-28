# Etapa 5 — Reflexion

| | |
|---|---|
| **Período** | 2026-11-28 a 2026-11-28 |
| **Status** | Concluída |
| **Ambiente** | Docker Compose, CPU (12 núcleos, sem GPU); Ollama `gemma4:e2b`, `OLLAMA_NUM_CTX=8192` |
| **Versões** | langgraph 1.2.20, langgraph-prebuilt 1.1.1, langchain-core 1.7.6 |

## 1. Objetivo

Implementar uma arquitetura de raciocínio alternativa ao ReAct, em grafo separado, com reflexão estruturada que
identifique problemas concretos da resposta inicial e influencie a revisão, reaproveitando ferramentas, evidência e o
verificador do projeto-base, sem inventar dados e com ciclos limitados.

## 2. Escopo

- **Dentro:** grafo `build_reflexion_graph`, nós `generate_initial_answer`, `reflect`, `revise_answer`,
  `verify_answer`, `evaluate_final_answer`; reflexão estruturada; validação da crítica do modelo; limite
  configurável; thread própria; testes offline e reais.
- **Fora (e por quê):** comparação controlada ReAct × Reflexion com conjunto comum (Etapa 6); seleção da
  arquitetura na API (Etapa 7).

## 3. Solução implementada

Referência: [docs/projeto-2-langgraph/reasoning-strategies.md](../../docs/projeto-2-langgraph/reasoning-strategies.md).

| Arquivo | Mudança |
|---|---|
| [app/graph/reflexion.py](../../app/graph/reflexion.py) | Novo: `ReflexionState`, reflexão estruturada (`deterministic_issues`, `ground_llm_issues`, `reflection_feedback`), nós, roteamento, `build_reflexion_graph`, `reflexion_config`, `run_reflexion` |
| [app/graph/nodes.py](../../app/graph/nodes.py) | `make_agent_node(..., node_name)`: o mesmo nó serve de resposta inicial e de revisão |
| [app/graph/run.py](../../app/graph/run.py) | `turn_input`/`run_react` aceitam campos de turno extras (o Reflexion zera `reflections` e `candidates`) |
| [app/integrated/service.py](../../app/integrated/service.py) | `agent_failure_instructions` extraída de `correction_feedback`, mesma ordem e texto |
| [app/config.py](../../app/config.py), `.env.example` | `GRAPH_REFLEXION_MAX_REFLECTIONS` (padrão 1, aceita 0 a 3) |

Grafo: `START → manage_history → [prefetch] → generate_initial_answer ⇄ tools → collect_evidence → verify_answer →
reflect → (revise_answer ⇄ tools → collect_evidence → verify_answer) → evaluate_final_answer → finalize → END`.

## 4. Decisões técnicas

| Decisão | Alternativas consideradas | Motivo |
|---|---|---|
| Reflexão = achados determinísticos (verificador + regras) + crítica do modelo em JSON validada | Só crítica do modelo; só verificador | O verificador e as regras são confiáveis, mas só veem afirmações e falhas conhecidas; o modelo vê completude e fonte, mas inventa problemas (5.1) |
| Reflexão sempre sobre a resposta inicial | Refletir só quando a verificação reprova | Sem isso seria o ReAct com outro texto de feedback; o ganho esperado está no que a verificação não pega |
| Revisão = mesmo nó do agente, com ferramentas | Chamada de reescrita sem ferramentas | A reflexão pode apontar dado faltante; a revisão busca com ferramenta real, nunca inventa |
| `evaluate_final_answer` escolhe a melhor candidata (não vazia, status, recência) | Sempre a revisão | Uma revisão pior que a inicial não é entregue (testado) |
| Crítica no modelo em modo JSON (o da verificação) | Modelo com tool calling | Mesma configuração das checagens JSON do projeto-base |
| Reaproveitar `finalize` e `correction_attempts`/`original_*` do `ReactState` | Estado e finalização próprios | Resposta cautelosa, ressalvas e status idênticos ao ReAct: só o raciocínio difere na Etapa 6 |
| Limite = 1 ciclo, configurável de 0 a 3 | Sem limite; fixo | Enunciado; cada ciclo custa 2 chamadas e 1 verificação na CPU |

## 5. Problemas encontrados e como foram resolvidos

### 5.1 A crítica do modelo revisava respostas corretas (5 de 5)

- **Sintoma:** 1ª execução real ([etapa-05-reflexion-live-v1.jsonl](../../docs/evidence/langgraph/etapa-05-reflexion-live-v1.jsonl)):
  as 5 respostas foram revisadas, 4 delas já `verified`. Exemplos: "missing_source" em resposta que citava
  "CoinPaprika … 21:32:06Z"; repetição literal de um aviso do verificador; um aviso (`warning`) de coerência virando
  motivo de revisão. Uma revisão saiu idêntica à inicial.
- **Causa:** o modelo de 2B quase sempre aponta algo; avisos entravam como problema (o ReAct não corrige por aviso).
- **Correção:** validação determinística da crítica (`ground_llm_issues`): repetição de achado conhecido
  descartada, "missing_source" descartado quando o provedor de toda evidência de mercado e um horário já estão na
  resposta; avisos só como contexto do prompt.
- **Resultado (2ª execução):** 3 de 5 sem revisão; descartes registrados (`unfounded_missing_source`: 2,
  `duplicates`: 1). A revisão de `api-compare` sobreviveu porque era legítima: a resposta tinha horário mas não o
  provedor, e a revisão acrescentou a fonte.

### 5.2 Resposta vazia escolhida no lugar da revisão

- **Sintoma:** 2ª execução, caso fora das fontes: resposta inicial vazia, revisão `unsupported`;
  `evaluate_final_answer` escolheu a vazia e o usuário recebeu "Não foi possível gerar uma resposta".
- **Causa:** sem afirmações, a resposta vazia sai `verified` e ganhava pelo status.
- **Correção:** resposta vazia perde para qualquer resposta com conteúdo (que o `finalize` ainda torna cautelosa se
  não passou). Teste `test_empty_initial_answer_loses_to_unsupported_revision_which_is_delivered_cautiously`.
- **Resultado (3ª execução):** a revisão chamou `get_price_history` e respondeu que o dado de abril de 2024 não estava
  disponível, sem inventar; `verified`.

## 6. Evidências e métricas

- Offline: `docker compose run --rm --no-deps -v "$PWD":/app app pytest -q` → **469 passed**, 45 deselected (21 novos
  em [tests/unit/test_graph_reflexion.py](../../tests/unit/test_graph_reflexion.py)).
- Real ([tests/integration/test_graph_reflexion_live.py](../../tests/integration/test_graph_reflexion_live.py)),
  `LANGSMITH_TRACING=false`:
  - 1ª execução (21:33 UTC), sem os filtros de 5.1: 5 passed, 434,40 s. [log](../../docs/evidence/langgraph/etapa-05-reflexion-live-v1.log)
  - 2ª execução (21:42 UTC), com os filtros: 5 passed, 292,89 s. [log](../../docs/evidence/langgraph/etapa-05-reflexion-live.log),
    [JSONL](../../docs/evidence/langgraph/etapa-05-reflexion-live.jsonl)
  - 3ª execução (21:48 UTC), após 5.2: contradição injetada + caso fora das fontes, 2 passed, 111,41 s.
    [log](../../docs/evidence/langgraph/etapa-05-reflexion-live-v3.log), [JSONL](../../docs/evidence/langgraph/etapa-05-reflexion-live-v3.jsonl)

| Caso | Execução | Ferramentas | Problemas (origem) | Status inicial → final | Escolhida | Chamadas ao modelo | Tokens entrada | Total (s) |
|---|---|---|---|---|---|---|---|---|
| api | 1ª | `get_market_data` | 1 reflexão (sem fundamento) | verified → verified | revisão (idêntica) | 4 | 7.493 | 42,8 |
| api | 2ª | `get_market_data` | 0 (1 descartado) | verified | inicial | 3 | 4.768 | 23,0 |
| api-compare | 1ª | 2× `get_market_data` | 1 reflexão | verified → verified | revisão | 4 | 8.857 | 62,1 |
| api-compare | 2ª | 2× `get_market_data` | 1 reflexão (provedor ausente) | verified → verified | revisão (fonte acrescentada) | 4 | 8.762 | 54,6 |
| rag | 1ª | `search_knowledge_base` | 1 verificador (aviso) + 1 reflexão (repetição) | verified → verified | revisão | 4 | 8.988 | 171,5 |
| rag | 2ª | `search_knowledge_base` | 0 (1 duplicata descartada) | verified | inicial | 3 | 5.539 | 104,4 |
| out-of-sources | 1ª | nenhuma | regra + verificador + reflexão | unsupported → verified | revisão (frase não sustentada removida) | 3 | 4.828 | 41,1 |
| out-of-sources | 2ª | `search_knowledge_base` | regra (vazia) + reflexão | verified (vazia) → unsupported | inicial vazia (5.2) | 4 | 8.374 | 49,4 |
| out-of-sources | 3ª | `get_price_history` (na revisão) | regra (vazia) + reflexão | verified (vazia) → verified | revisão | 4 | 9.884 | 65,1 |
| api+rag | 1ª | `search_knowledge_base`, `get_market_data` | 1 verificador (aviso) + 1 reflexão | verified → verified | revisão | 4 | 9.481 | 114,8 |
| api+rag | 2ª | `search_knowledge_base`, `get_market_data` | 0 (1 descartado) | verified | inicial | 3 | 5.906 | 59,1 |
| contradição injetada | 3ª | `get_market_data` | 2 verificador (contradição E1, `direction_mismatch`) | contradicted → verified | revisão | 3 (+1 roteirizada) | 3.686 | 43,4 |

- **Correção fundamentada (contradição injetada):** a 1ª resposta foi roteirizada depois da chamada real à
  ferramenta ("US$ 150.000,00, com alta de 12,5%"); verificação, reflexão e revisão reais. A revisão entregou "US$
  59.182,09 … −0,84% (CoinPaprika, coletado em 2026-11-28T21:50:03Z)", exatamente a observação real
  (`price_usd` 59182.09). A crítica do modelo repetiu a contradição e foi descartada como duplicata.
- **Fundamentação da crítica:** nas 12 reflexões reais, 0 ids de evidência inventados e 0 ferramentas inexistentes; as
  ferramentas sugeridas (`get_market_data`, `get_price_history`, `search_knowledge_base`) existem.
- **Custo:** a reflexão é sempre +1 chamada (9,4–20,1 s na CPU, 592–1.400 tokens de entrada nas 12 reflexões); a
  revisão, quando acontece, +1 chamada com o contexto inteiro (2.331–3.591 tokens de entrada).

## 7. Limitações conhecidas

1. **Variação entre execuções:** o caso fora das fontes teve três comportamentos iniciais diferentes (recusa com
   oferta, resposta vazia duas vezes). Uma execução por caso não mede taxa; a Etapa 6 repete com o conjunto comum.
2. **Filtro de "missing_source" é heurístico** (primeiro nome do provedor + padrão de horário): uma resposta que cite
   "CoinPaprika" e uma hora de outro dado passaria.
3. **Duplicata por semelhança de texto** (limiar 0,6): crítica que diz o mesmo com outras palavras ainda pode gerar
   revisão.
4. **A crítica do modelo também pode errar para menos** (não apontar algo real); só os achados determinísticos são
   garantidos.
5. Herdados: falso positivo `numeric_comparison` ("maior variação negativa"), afirmações sobre a própria conversa sem
   evidência.
6. A regra "resposta vazia" do projeto-base sugere `get_market_data` para histórico quando a pergunta não bate o
   padrão de histórico (ex.: "no dia do halving de abril de 2024"); a revisão escolheu `get_price_history` por conta
   própria.

## 8. Aprendizados

- Com modelo pequeno, a crítica do próprio modelo precisa passar pelo mesmo crivo que a resposta: validar o que ela
  cita contra a evidência real e contra a própria resposta reduziu as revisões de 5/5 para as que tinham motivo.
- Separar a reflexão em achados determinísticos e crítica do modelo deixa claro, no registro, de onde veio cada
  correção (`issues_by_origin`), o que a Etapa 6 usa para medir o impacto da reflexão.

## 9. Pendências e insumos para a próxima etapa

- Etapa 6: conjunto comum (~15–20 casos, a partir de `evaluation/phase5_dataset.json`) rodado nas duas arquiteturas
  com as mesmas condições; métricas do enunciado (correção, fundamentação, ferramentas, eficiência, coerência,
  verificação, latência, tokens, iterações); LangSmith opcional; `metadata["reflexion"]` e `llm_calls` já trazem
  iterações, tokens e origem das correções.
