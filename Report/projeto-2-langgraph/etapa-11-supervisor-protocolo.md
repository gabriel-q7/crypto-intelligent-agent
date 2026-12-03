# Etapa 11 — Supervisor hierárquico, protocolo de cooperação e fronteira de estado

| | |
|---|---|
| **Período** | 2026-11-28 a 2026-11-28 |
| **Status** | Concluída |
| **Ambiente** | Docker Compose, CPU; Ollama `gemma4:e2b` |
| **Versões** | langgraph 1.2.20, langgraph-checkpoint-sqlite 3.1.3, langchain-core 1.7.6 |

## 1. Objetivo

Integrar pesquisa e verificação num supervisor que decide se delega, coordena, avalia, pede no máximo uma revisão e
compõe a resposta, mantendo o caminho de agente único, o checkpointer, as threads e o Mem0.

## 2. Escopo

- **Dentro:** `supervisor.py`, `run.py`, roteamento, protocolo, composição, persistência, testes offline de
  supervisor/estado/threads/API.
- **Fora:** ligar o supervisor à API/Streamlit (Etapa 7 do projeto 2, pendente; o enunciado proíbe redesenhar APIs).

## 3. Solução implementada

Referências: [multi-agent-architecture.md](../../docs/projeto-2-langgraph/multi-agent-architecture.md),
[agent-cooperation-protocol.md](../../docs/projeto-2-langgraph/agent-cooperation-protocol.md).

| Arquivo | Mudança |
|---|---|
| [app/graph/multi_agent/supervisor.py](../../app/graph/multi_agent/supervisor.py) | Novo: `SupervisorState`, `plan_request`, `build_task`, `revision_task`, `choose_attempt`, `compose_answer`, nós, `build_supervisor_graph` |
| [app/graph/multi_agent/run.py](../../app/graph/multi_agent/run.py) | Novo: `MultiAgentRun`, `multi_agent_config`, `supervisor_input`, `run_multi_agent` |
| [app/graph/multi_agent/__init__.py](../../app/graph/multi_agent/__init__.py) | API pública do pacote |

```text
START → plan ─┬─(direct)→ single_agent → finalize → END
              └─(delegate)→ manage_history → assign_research → research → verification → review
review ─┬─(revise)→ request_revision → research
        └─(accept | accept_with_uncertainty)→ compose → finalize → END
```

## 4. Decisões técnicas

| Decisão | Alternativas consideradas | Motivo |
|---|---|---|
| Especialistas chamados **de dentro de um nó** do supervisor (grafo compilado + `invoke` com contrato) | Subgrafo adicionado direto como nó (estado com chaves em comum) | Esquemas diferentes; só o contrato atravessa. Com chaves em comum, `messages` do especialista iria para o estado do pai |
| Roteamento por regra (`plan_request`) | Modelo decide a rota | O `gemma4:e2b` ignora instruções de roteamento (projeto 1, Fase 5, 5.11); regra é testável e reproduzível |
| Caminho simples = grafo ReAct do projeto 2 inteiro | Pesquisa sem verificação para perguntas simples | Enunciado: "rotear pedidos simples ao grafo de agente único existente"; ele já tem verificação e correção única |
| Composição final por código (`compose_answer`) | Supervisor chama o modelo para redigir | Texto novo do modelo seria afirmação não verificada depois da verificação; a resposta cautelosa do projeto-base já remove/marca o que falhou |
| Escolher a melhor tentativa (status, lacunas, recência) | Sempre a revisão | Revisão pior que a original não é entregue (mesma regra do Reflexion) |
| `decision` explícito (`revise`, `accept`, `accept_with_uncertainty`) gravado pelo nó `review` | Só aresta condicional | Fica no estado, no checkpoint e no trace |
| Thread `<sessão>:multi_agent` com o mesmo `SqliteSaver` | Arquivo novo de checkpoints | Mesmo padrão do Reflexion: esquemas diferentes em threads diferentes |
| `messages` do supervisor guarda só pergunta e resposta entregue | Guardar mensagens dos especialistas | Conversa compartilhada mínima; o estado privado não acumula |
| Contexto da conversa para a pesquisa = memória (resumo/Mem0) + turnos selecionados por `manage_history`, em texto na tarefa | Repassar mensagens | Contrato em texto; mesmo recorte por orçamento do ReAct |
| Configurações da avaliação por parâmetro (`routing`, `verify`) | Três grafos separados | Mesma montagem, mesmas peças: só a coordenação muda entre B e C |

## 5. Problemas encontrados e como foram resolvidos

Nenhum bloqueio de implementação. Um ponto verificado em teste: a chamada de um grafo compilado dentro de um nó do
supervisor com checkpointer SQLite funciona com persistência por invocação (o subgrafo herda o checkpointer em
namespace próprio e começa vazio a cada chamada) — `test_shared_state_has_no_private_specialist_history` e
`test_parent_checkpoint_persists_conversation_per_thread` rodam com `SqliteSaver` real em arquivo temporário.

## 6. Evidências e métricas

- Offline: `docker compose run --rm --no-deps -v "$PWD":/app app pytest -q` → **501 passed**, 45 deselected (ao fim desta etapa; 502 depois da Etapa 12)
  (32 novos em [tests/unit/test_multi_agent.py](../../tests/unit/test_multi_agent.py); os 469 anteriores inalterados).

| Teste | O que prova |
|---|---|
| `test_supervisor_routes_simple_requests_to_the_single_agent` (7 casos), `test_routing_can_be_forced_for_the_evaluation_configurations` | Decisão de delegação e fontes |
| `test_supervisor_graph_structure` | Nós/arestas do supervisor; configuração B sem verificação nem agente único |
| `test_simple_request_goes_to_the_existing_single_agent_graph` | Caminho simples executa o ReAct (com a verificação dele) |
| `test_delegation_verification_and_one_revision_change_the_final_answer` | Sequência e numeração do protocolo (11 mensagens), revisão sem repetir chamadas, resposta muda de "US$ 90.000" para o valor da evidência |
| `test_revision_limit_is_one_and_unresolved_issues_are_communicated` | Uma revisão; contradição restante removida e aviso entregue; `accept_with_uncertainty` |
| `test_unsupported_claims_are_marked_and_gaps_declared`, `test_worse_revision_is_not_delivered` | Resposta cautelosa; revisão pior descartada |
| `test_configuration_b_delivers_research_without_verification` | Configuração B não chama o verificador |
| `test_max_revisions_is_validated`, `test_graph_settings_reject_more_than_one_revision` | Limite de revisão no código e na configuração |
| `test_shared_state_has_no_private_specialist_history` | Checkpoint do supervisor sem `ToolMessage`, sem abertura da tarefa, sem contexto de recuperação |
| `test_parent_checkpoint_persists_conversation_per_thread` | Conversa acumula na thread, o 2º turno entrega a conversa anterior à pesquisa, threads isoladas |
| `test_api_routes_and_agent_reply_schema_are_unchanged` | Rotas e esquema `AgentReply` da API iguais aos do projeto 1 |

## 7. Limitações conhecidas

1. Roteamento por regex: pergunta complexa com vocabulário fora dos padrões vai ao agente único (que continua
   funcional, só sem a coordenação).
2. A composição determinística não reescreve: se a pesquisa redigir mal, a resposta final herda o texto (com as
   ressalvas da verificação).
3. Custo de verificação (NLI + coerência) não entra em `llm_calls`: o `VerificationService` do projeto-base não expõe
   tokens. Latência total sim.

## 8. Aprendizados

- A fronteira de estado fica garantida pelo desenho (esquemas diferentes + contrato no nó), não por disciplina:
  o teste só confirma.

## 9. Pendências e insumos para a próxima etapa

Execuções reais A/B/C com o mesmo modelo, ferramentas e perguntas; caso controlado para medir se a verificação muda
o resultado; traces no LangSmith.
