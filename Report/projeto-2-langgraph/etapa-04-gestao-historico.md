# Etapa 4 — Gestão do histórico

| | |
|---|---|
| **Período** | 2026-11-28 a 2026-11-28 |
| **Status** | Concluída |
| **Ambiente** | Docker Compose, CPU (12 núcleos, sem GPU); Ollama `gemma4:e2b`, `OLLAMA_NUM_CTX=8192` |
| **Versões** | langchain-core 1.7.6 (`trim_messages`, `count_tokens_approximately`), langgraph 1.2.20, langgraph-checkpoint-sqlite 3.1.3 |

## 1. Objetivo

Impedir o estouro de contexto com o histórico acumulado no checkpoint: filtragem e recorte sem chamadas de
ferramenta órfãs, preservando instruções do sistema e a pergunta, reaproveitando resumo e Mem0 sem repetição.
Resolver também os pontos abertos da Etapa 3 (evidência × contexto, mensagens internas, crescimento).

## 2. Escopo

- **Dentro:** nó `manage_history`, filtragem, recorte por orçamento, resumo + Mem0 no prompt, evidência alinhada
  ao contexto (opção 1 aprovada em 2026-11-28), resposta entregue no estado, testes offline e reais.
- **Fora (e por quê):** sumarização de observações antigas (o recorte bastou nas medições; fica como melhoria);
  gravação dos turnos no SQLite de conversas e manutenção de resumo/Mem0 a partir do grafo (Etapa 7, serviço).

## 3. Solução implementada

Referência: [docs/projeto-2-langgraph/langgraph-memory-management.md](../../docs/projeto-2-langgraph/langgraph-memory-management.md).

| Arquivo | Mudança |
|---|---|
| [app/graph/memory.py](../../app/graph/memory.py) | `internal_message`, `split_turns`, `clean_turn`, `select_history` (`trim_messages`) |
| [app/graph/nodes.py](../../app/graph/nodes.py) | Nó `manage_history`; `context_messages` no `agent`; evidência com observações anteriores visíveis; mensagens internas marcadas; `finalize` troca o rascunho pela resposta entregue |
| [app/graph/state.py](../../app/graph/state.py), [run.py](../../app/graph/run.py), [builder.py](../../app/graph/builder.py) | `session_id`, `history_ids`, `memory_context`; `history_max_tokens` e `memory` na montagem; limite de passos +1 |
| [app/integrated/history.py](../../app/integrated/history.py) | `SessionHistoryAdapter.context` extraído de `load` (resumo + Mem0 sem a janela), sem mudar `load` |

Grafo: `START → manage_history → [prefetch] → agent ⇄ tools → collect_evidence → [verify_response → revise_response]
→ finalize → END`.

## 4. Decisões técnicas

| Decisão | Alternativas consideradas | Motivo |
|---|---|---|
| Evidência = observações vistas pelo modelo (turno + anteriores mantidas), horário original, `context: previous_turn` (aprovada em 2026-11-28) | Exigir nova consulta de todo dado citado | Verificação coerente com o contexto; menos chamadas. Risco: dado antigo reaproveitado, sempre com horário |
| Recorte por turno inteiro com `trim_messages(start_on="human")` após filtrar as internas | Recorte por mensagem; janela fixa de N mensagens | Garante pares chamada/resultado; orçamento em tokens em vez de contagem |
| Nada apagado do checkpoint (seleção por `history_ids`) | `RemoveMessage` das mensagens antigas | Checkpoint continua auditável; recorte é decisão por turno |
| Orçamento padrão = `CONTEXT_BUDGET_TOKENS` (3.000) do projeto-base | Novo parâmetro | Reuso da configuração existente; cabe em `num_ctx` 8.192 com prompt, esquemas e turno atual |
| Resumo só com turnos recortados ou thread vazia | Sempre; nunca | Sem repetir o que está nas mensagens; cobre o que saiu |
| Memória no prompt do sistema via campo `memory_context` | `SystemMessage` em `messages` | Não acumula no checkpoint nem entre turnos |
| Extrair `SessionHistoryAdapter.context` | Reimplementar resumo + Mem0 no grafo | Sem duplicar a regra de exclusão de memórias já presentes |

## 5. Problemas encontrados e como foram resolvidos

### 5.1 Testes antigos esperavam evidência só do turno

- **Sintoma:** `test_follow_up_resumes_from_checkpoint_in_a_separate_request` e o teste de trajetória da Etapa 2
  falharam após a mudança.
- **Causa:** comportamento novo aprovado (observação anterior visível entra na evidência).
- **Correção:** asserções atualizadas para o comportamento decidido: trajetória só do turno; evidência com a
  observação anterior marcada e o horário original.

### 5.2 Cenário do teste de resumo não recortava

- **Sintoma:** o teste esperava resumo no 3º turno, mas nada havia sido recortado.
- **Causa:** tamanhos de mensagem pequenos demais para o orçamento.
- **Correção:** tamanhos ajustados para que só o 3º turno recorte (asserção `dropped_turns == 1`).

### 5.3 Seguimento ainda saiu `contradicted`, por outro motivo

- **Sintoma:** no teste real, o turno 2 ("E o Ethereum? Qual dos dois teve a maior variação em 24h?") teve as duas
  afirmações numéricas sustentadas (BTC −0,72% pela observação do turno anterior, ETH −1,18%), mas status
  `contradicted` com 1 erro lógico.
- **Causa:** regra determinística `numeric_comparison` do verificador do projeto-base. Reexecutada isoladamente:
  "compara ETH e BTC em percent_change_24h, mas os dados são ETH=-1.18 e BTC=-0.72". A resposta disse "maior
  variação percentual **negativa**" (maior magnitude), o que está certo; a regra lê "maior" como maior valor.
- **Situação:** falso positivo herdado, independente da gestão de histórico; afeta todas as arquiteturas igualmente.
  Registrado como limitação; não corrigido nesta etapa.

## 6. Evidências e métricas

- Offline: `docker compose run --rm --no-deps -v "$PWD":/app app pytest -q` → **448 passed**, 38 deselected (13
  novos em [tests/unit/test_graph_memory.py](../../tests/unit/test_graph_memory.py)). Suíte da Fase 5 inalterada
  após a extração de `SessionHistoryAdapter.context` (435 passed antes dos testes novos).
- Real (2026-11-28 ~20:07–20:14 UTC): `pytest -m "integration or network" tests/integration/test_graph_memory_live.py`
  → **1 passed** em 394,54 s (8 turnos). Log: [etapa-04-memory-live.log](../../docs/evidence/langgraph/etapa-04-memory-live.log);
  JSONL: [etapa-04-memory-live.jsonl](../../docs/evidence/langgraph/etapa-04-memory-live.jsonl).

| Turno | Caso | Ferramentas | Tokens de entrada reais (1ª chamada) | Turnos mantidos / anteriores | Mensagens filtradas | Histórico estimado (tokens) | Evidência anterior | Verificação | Total (s) |
|---|---|---|---|---|---|---|---|---|---|
| 1 | API | `get_market_data` | 1.882 | 0 / 0 | 0 | 0 | — | verified | 32,7 |
| 2 | Seguimento | `get_market_data` (ETH) | 2.335 | 1 / 1 | 0 | 263 | BTC | contradicted → corrigido (5.3) | 37,2 |
| 3 | RAG | `search_knowledge_base` | 2.918 | 2 / 2 | 2 | 662 | BTC, ETH | verified | 54,3 |
| 4 | SQL | `query_market_database` | 3.816 | 3 / 3 | 2 | 1.535 | +RAG | verified | 28,1 |
| 5 | RAG | `search_knowledge_base` | 4.458 | 4 / 4 | 2 | 1.976 | +SQL | verified | 73,2 |
| 6 | API | `get_global_market` | 5.407 | 5 / 5 | 2 | 2.893 | +RAG | verified | 8,8 |
| 7 | API + RAG | `get_asset_profile`, `get_market_data` | 5.268 | 5 / 6 | 2 | 2.832 | (turno 1 saiu) | verified | 90,4 |
| 8 | Seguimento | 3× `get_market_data` | 4.615 | 4 / 7 | 2 | 2.205 | (turnos 1–3 saíram) | verified (com correção) | 67,5 |

- O contexto cresceu até o orçamento (turno 6: 5.407 tokens reais) e parou de crescer quando o recorte começou
  (turnos 7 e 8), sempre abaixo de `num_ctx` 8.192.
- As 2 mensagens filtradas por turno a partir do 3º são o feedback de correção e o rascunho do turno 2.
- Turno 8 ("Dos ativos que consultamos ao vivo nesta conversa, qual estava com o maior preço?"): com o turno 1
  recortado, o modelo reconsultou BTC, ETH e USDT ao vivo e respondeu "o Bitcoin (BTC) estava com o maior preço
  atual, atingindo $59,294.84 USD", com 4/4 afirmações sustentadas.
- Mem0 e resumo: 0 memórias e nenhum resumo neste teste, porque a manutenção do projeto-base não roda sem o
  serviço gravando os turnos no SQLite de conversas (Etapa 7). O caminho foi validado offline com o adaptador real
  (`test_real_adapter_context_reuses_summary_and_mem0_and_skips_memories_already_in_context`).

## 7. Limitações conhecidas

1. Falso positivo da regra `numeric_comparison` com "maior variação negativa" (5.3), herdado do projeto-base.
2. Tokens estimados (~4 caracteres/token) no recorte; o número real só aparece depois, em `llm_calls`.
3. Turno atual nunca recortado: uma comparação com 7 consultas pré-feitas pode sozinha ocupar boa parte do
   contexto.
4. Resumo e Mem0 dependem da manutenção do projeto-base alimentada pelo serviço (Etapa 7); não exercitados no
   teste real desta etapa.
5. Afirmações sobre a própria conversa seguem sem evidência de ferramenta (herdado).

## 8. Aprendizados

- Recortar por turno, depois de filtrar o que é controle interno, resolve a consistência de tool calls sem lógica
  especial: `start_on="human"` passa a ser suficiente.
- Manter o checkpoint completo e selecionar por turno separa duas coisas: o que foi executado (auditoria) e o que
  o modelo vê (contexto).

## 9. Pendências e insumos para a próxima etapa

- Etapa 5 (Reflexion): grafo separado com `generate_initial_answer → reflect → revise_answer →
  evaluate_final_answer`, reaproveitando ferramentas, `manage_history`, evidência e `VerificationService`; reflexão
  estruturada; 1 reflexão + 1 revisão; thread própria (`<sessão>:reflexion`).
