# Arquitetura multiagente (Stage 2): supervisor hierárquico + pesquisa + verificação

Referência do sistema como ele é agora. Narrativa das decisões e problemas: diário das Etapas 9 a 13
([Report/projeto-2-langgraph/](../../Report/projeto-2-langgraph/)). Protocolo entre agentes:
[agent-cooperation-protocol.md](agent-cooperation-protocol.md). Escolha do orquestrador:
[orchestrator-comparison-autogen.md](orchestrator-comparison-autogen.md).

## Visão geral

```text
                         ┌───────────────────────── SUPERVISOR (grafo pai, checkpointer SQLite) ─────────────────────────┐
 pergunta ──► plan ──┬─(direct)──► single_agent ── grafo ReAct do projeto 2 (inalterado) ───────────────┐                 │
                     │                                                                                   ▼                 │
                     └─(delegate)► manage_history ► assign_research ► research ─► verification ─► review ─┬─► compose ─► finalize ─► resposta
                                                                         ▲                                │
                                                                         └──────── request_revision ◄─────┘ (no máximo 1)
                         └───────────────────────────────────────────────────────────────────────────────────────────────┘
   research      = subgrafo RESEARCH AGENT:     receive_task ► [prefetch] ► researcher ⇄ tools ► collect_evidence ► compile_findings
   verification  = subgrafo VERIFICATION AGENT: receive_findings ► check_claims ► assess_evidence ► compose_report
```

Código: [app/graph/multi_agent/](../../app/graph/multi_agent/).

| Arquivo | Conteúdo |
|---|---|
| `contracts.py` | Contratos Pydantic: `Plan`, `ResearchTask`, `ResearchResult`, `VerificationTask`, `VerificationReport`, `ProtocolEvent`, `shared_observation` |
| `research.py` | `ResearchState` (privado), nós, `build_research_graph`, `run_research` |
| `verification.py` | `VerificationState` (privado), avaliação de idade da evidência e lacunas, `build_verification_graph`, `run_verification` |
| `supervisor.py` | `SupervisorState` (compartilhado), `plan_request`, nós, composição final, `build_supervisor_graph` |
| `run.py` | `MultiAgentRun`, `multi_agent_config`, `supervisor_input`, `run_multi_agent` |
| `delegation.py` | Transporte da pesquisa: `LocalResearchRunner` (subgrafo no processo) ou o cliente A2A (Stage 3) |
| `events.py`, `streaming.py` | Stage 3: `ExecutionEvent` publicados pelos nós e `stream_multi_agent` (base do SSE) |
| `human_review.py` | Stage 3: nós `human_review` e `reverify_edit` (pausa com `interrupt()` e decisão do revisor) |
| `service.py` | Stage 3: `MultiAgentService` da API (lease por thread, timeout, revisão, auditoria) |
| `report.py` | Conversão do resultado para o `CryptoReport` existente |
| `intake.py` | Stage 4: nós `intake` e `close_refused` (entrada por `messages` no Agent Server) |
| `wiring.py` | `compile_supervisor`: o mesmo grafo para a API e para o Agent Server |

A organização sugerida no enunciado (`app/agents/langgraph/{supervisor,specialists,contracts}`) foi adaptada ao
repositório: o código LangGraph do projeto 2 já vive em `app/graph/`, e cada componente cabe em um módulo (sem
subpacotes de um arquivo só).

## Supervisor

| Nó | Responsabilidade |
|---|---|
| `plan` | `plan_request`: fontes pedidas (`api`, `history`, `sql`, `rag`) e motivos de delegação (`multiple_sources`, `network_comparison`, `multi_asset_comparison`, `analysis`). Sem motivo → `direct` |
| `single_agent` | Pergunta simples: chama o grafo ReAct do projeto 2 (ferramentas, verificação e correção única próprias), passando só perguntas e respostas anteriores da thread |
| `manage_history` | O mesmo nó do ReAct: recorte do histórico por orçamento + resumo/Mem0 (`memory_context`) |
| `assign_research` | Monta a `ResearchTask` (objetivo, restrições fixas + período, ativos, fontes esperadas, contexto da conversa) |
| `research` | Invoca o subgrafo de pesquisa; anexa o `ResearchResult` em `attempts` |
| `verification` | Monta a `VerificationTask` e invoca o subgrafo de verificação; anexa o relatório à tentativa |
| `review` | Lê `needs_revision` e o contador: `revise`, `accept` ou `accept_with_uncertainty` (limite atingido) |
| `request_revision` | Nova tarefa com as instruções da verificação, os achados anteriores e a evidência compartilhada |
| `compose` | Escolhe a melhor tentativa e redige a resposta por código (abaixo) |
| `finalize` | Grava a resposta em `messages` (conversa da thread) e fecha `execution_metadata` |

**Roteamento por regra, não por modelo.** O `gemma4:e2b` ignora instruções de roteamento (projeto 1, Fase 5,
seção 5.11); a decisão "delegar ou não" é feita com os mesmos detectores do projeto-base (`HISTORY`, `COMPARISON`,
`network_comparison`, `find_assets`) mais três padrões (mercado, banco local, conceito). `routing="delegate"` ou
`"direct"` força o caminho (configurações da avaliação).

**Composição determinística.** O supervisor não chama o modelo para redigir a resposta final: um texto novo seria
uma afirmação não verificada. `compose`:

1. escolhe a tentativa não vazia de melhor status de verificação (`verified` > `partially_verified` >
   `unsupported` > `contradicted` > `verification_failed`), com menos lacunas; empate → a mais recente. Uma revisão
   pior não é entregue;
2. resposta verificada sai como a pesquisa escreveu; não verificada passa por `cautious_answer` (projeto-base):
   frases contraditas removidas, não sustentadas marcadas "(não confirmado pelas fontes consultadas)", aviso com as
   pendências;
3. lacunas restantes (ativos sem evidência, parte da pergunta não coberta, evidência antiga) viram "Limitações:";
4. `deliverable_answer` (projeto-base): ressalva de recomendação, resposta vazia, aviso de não verificada.

## Agente de pesquisa

Reaproveita o laço ReAct do projeto 2 (`make_agent_node`, `ToolNode` com o mesmo tratamento de erro e medição de
latência, `tools_condition`, `collect_evidence`, `make_prefetch_node`) com um prompt de papel acrescentado ao prompt
do agente integrado (`RESEARCH_PROMPT`). Ferramentas: as 9 do projeto-base — CoinPaprika (6), SQLite via
Text-to-Query, Chroma ou pgvector (conforme `VECTOR_BACKEND`) via Retrieval Agent com Query Rewriting, cálculo determinístico. Nenhuma ferramenta nova.

`compile_findings` monta o `ResearchResult` por código a partir das observações reais:

| Campo | Origem |
|---|---|
| `summary` | Última resposta do modelo (achados redigidos, uma frase por linha, linha "Lacunas:" opcional) |
| `findings` | `extract_claims` (verificador do projeto-base) sobre o `summary`, cada achado com ids de evidência candidatos (`select_evidence`) |
| `evidence` | Observações das tentativas anteriores + desta, em formato compartilhado (sem o contexto `retrieval` do RAG) |
| `sources` | `sources_from` (provedor, ferramenta, endpoint, horários) |
| `uncertainties` | Falhas de ferramenta, consultas SQL sem linhas e frases de limitação do `summary` |
| `missing_information` | Regras de falha do projeto-base (`agent_failure_instructions`: recusa sem consulta, comparação sem base de conhecimento, histórico sem `get_price_history`, resposta vazia) + ativos sem nenhuma evidência |
| `tools_used` | Resumo (ferramenta, categoria, ok, tipo de erro) de todas as tentativas |

A mensagem humana do especialista é a **pergunta original**; a tarefa (objetivo, restrições, ativos, fontes
esperadas, contexto da conversa) vai no prompt do sistema. Na revisão (tentativa 2) o subgrafo pula a pré-consulta e
o prompt do sistema traz também as instruções da verificação, os achados anteriores e a evidência já coletada (com
id, fonte e horário): reescreve sem repetir chamadas, mas pode consultar uma ferramenta para o dado que falta.

Compatibilidade com o `gemma4:e2b`: uma instrução de formato "uma frase por linha" no papel da pesquisa fazia o
modelo escrever as chamadas de ferramenta como texto (Etapa 12, seção 5.1). O formato vale só para a resposta
depois das observações, e uma chamada escrita como texto vira lacuna (`text_tool_calls`) em vez de achado.

## Agente de verificação

| Nó | O que faz |
|---|---|
| `receive_findings` | Valida a `VerificationTask` |
| `check_claims` | `VerificationService.verify` do projeto-base: afirmações → evidência relevante → checagem numérica/consenso e NLI local (Ollama, modo JSON) → coerência lógica (regras + modelo) → status agregado |
| `assess_evidence` | Idade da evidência: dado ao vivo (`get_market_data`, `get_market_details`, `get_global_market`) mais velho que `GRAPH_MULTI_AGENT_LIVE_MAX_AGE_MINUTES` (60) ou snapshot SQL mais velho que `GRAPH_MULTI_AGENT_SNAPSHOT_MAX_AGE_HOURS` (24). Histórico diário e documentos não entram. Lacunas: as declaradas pela pesquisa + ativos da pergunta sem evidência |
| `compose_report` | `VerificationReport` + instruções acionáveis (`CORRIJA`/`QUALIFIQUE` do projeto-base, `COMPLETE`, `ATUALIZE`, `INFORME A DATA`) + `needs_revision` |

`needs_revision` = verificação concluída **e** (status pede correção pela política do projeto-base **ou** há lacuna
**ou** há dado ao vivo antigo numa pergunta sobre valor atual). `verification_failed` nunca pede revisão (não dá
para saber o que corrigir): a resposta sai marcada como não verificada.

## Estado compartilhado × privado

| Estado | Esquema | Onde vive | Conteúdo |
|---|---|---|---|
| **Compartilhado** | `SupervisorState` | Checkpoint da thread `<sessão>:multi_agent` | `messages` (só pergunta e resposta entregue), `user_query`, `plan`, `task` (objetivo e restrições), `research` (achados + evidência compartilhada), `verification` (relatório), `attempts`, `revision_count`, `decision`, `final_response`, `protocol`, `llm_calls` (custo), `execution_metadata` |
| **Privado — pesquisa** | `ResearchState` | Só durante a invocação | Mensagens do especialista (abertura, `AIMessage` com `tool_calls`, `ToolMessage`), argumentos e saídas brutas das ferramentas, contexto de recuperação do RAG (consultas reescritas, distâncias), rascunho |
| **Privado — verificação** | `VerificationState` | Só durante a invocação | Itens de evidência, resultado bruto intermediário |

A fronteira é garantida pela forma de integração: cada especialista é um grafo compilado chamado **dentro de um nó**
do supervisor, com entrada e saída mapeadas para contratos. O nó devolve ao pai só o resultado validado; o estado
interno não tem campo correspondente no `SupervisorState`. Testado em
`test_shared_state_has_no_private_specialist_history` (checkpoint inspecionado: nenhuma `ToolMessage`, nenhuma
mensagem de abertura, nenhum contexto de recuperação). Raciocínio oculto não existe no protocolo: o que circula são
achados, evidência e relatórios.

## Persistência e threads

- Supervisor compilado com o checkpointer do projeto 2 (`open_checkpointer`, `data/langgraph_checkpoints.sqlite3`).
  Thread `thread_id_for(sessão, "multi_agent")` = `<sessão>:multi_agent`, separada das threads ReAct e Reflexion
  (esquemas de estado diferentes).
- Subgrafos compilados **sem** checkpointer próprio: persistência por invocação (padrão do LangGraph). Dentro do turno
  herdam o checkpointer do pai em namespace próprio; cada chamada começa vazia. Nada do estado privado acumula entre
  turnos.
- O caminho `single_agent` chama o grafo ReAct do mesmo jeito (por invocação), com o histórico de perguntas e
  respostas da thread do supervisor; Mem0 e recorte são feitos por ele.
- O SQLite de conversas continua sendo a fonte da verdade das mensagens exibidas; Mem0 entra pelo
  `MemoryProvider` do projeto 2 (`SessionHistoryAdapter.context`) **só** quando o grafo é montado com
  `build_supervisor_graph(memory=...)`. O caminho servido (`compile_supervisor`, usado pela API `/multi-agent` e pelo
  Agent Server) não passa `memory` e roda sem Mem0.
- No Agent Server (Stage 4) o checkpointer não é o SQLite: é o PostgreSQL do servidor, injetado pelo runtime
  ([deployment-agent-server.md](deployment-agent-server.md)).

## Observabilidade (LangSmith)

Sem código de tracing novo: os grafos rodam com callbacks LangChain, e com `LANGSMITH_TRACING=true` cada execução
gera a árvore `multi_agent_supervisor` → nós do supervisor → `research_agent` / `verification_agent` /
`single_agent` (nome via `run_name`) → nós dos especialistas → chamadas ao modelo e ferramentas. Metadados:
`architecture=multi_agent`, `agent`, `attempt`; tags `multi_agent`, `specialist:research`,
`specialist:verification`, `agent:single`. O registro `protocol` (no estado e em `MultiAgentRun.protocol`) dá a
mesma sequência sem LangSmith. Sem a variável, nada muda na execução local. Evidência:
[multi-agent-evidence.md](multi-agent-evidence.md).

## Modelo e tool calling

Ollama continua o provedor padrão: pesquisa e agente único usam o `ChatOllama` sem modo JSON (tool calling nativo);
verificação (NLI, coerência) usa o `ChatOllama` em modo JSON, como no projeto-base. Nenhuma API paga. Compatibilidade
com o `gemma4:e2b` medida nas execuções reais da Etapa 12: depois da correção do prompt, tool calling nativo em
todas as pesquisas.

## Configuração

| Variável | Padrão | Faixa |
|---|---|---|
| `GRAPH_MULTI_AGENT_MAX_REVISIONS` | 1 | 0 a 1 (valor maior é recusado) |
| `GRAPH_MULTI_AGENT_LIVE_MAX_AGE_MINUTES` | 60 | — |
| `GRAPH_MULTI_AGENT_SNAPSHOT_MAX_AGE_HOURS` | 24 | — |

## Uso

```python
from app.graph import open_checkpointer, thread_id_for
from app.graph.multi_agent import build_supervisor_graph, multi_agent_config, run_multi_agent

graph = build_supervisor_graph(c.tool_llm, list(c.integrated.tools.values()), verifier=c.integrated.verifier,
                               checkpointer=open_checkpointer("data/langgraph_checkpoints.sqlite3"),
                               memory=c.integrated.history.context)
run = run_multi_agent(graph, "O que é Proof of Stake e qual é o preço atual do ETH?", session_id=session,
                      config=multi_agent_config(thread_id_for(session, "multi_agent")))
run.answer, run.route, run.protocol, run.attempts, run.verification
```

No Stage 2 o supervisor não estava ligado à API nem ao Streamlit: endpoints e esquemas de resposta ficaram inalterados
(testado em `test_api_routes_and_agent_reply_schema_are_unchanged`). Desde o Stage 3 está, pelas rotas novas descritas
abaixo.

## Stage 3: exposição na aplicação, A2A, HITL e governança

A partir do Stage 3 o supervisor **está ligado à API e ao Streamlit** por rotas novas (`/multi-agent/...`); as rotas
e esquemas anteriores continuam inalterados (o teste acima agora compara com `API_ROUTES | STAGE3_ROUTES`).

```text
                 ┌──────────── processo app (FastAPI :8000) ────────────┐        ┌─ research-agent (:8001) ─┐
POST /runs/stream│ MultiAgentService ── lease por thread (409)           │        │ A2A JSON-RPC (a2a-sdk)    │
  ──────────────▶│   plan → research ──── A2A SendMessage/GetTask ──────┼──────▶ │ ResearchAgentExecutor     │
  ◀── SSE ───────│        → verification → review → compose             │ ◀──────┼ subgrafo de pesquisa      │
                 │        → human_review ⇄ reverify_edit → finalize     │artefato│ (ferramentas read-only)   │
POST /review ───▶│   Command(resume=decisão)  · auditoria · monitor     │        └───────────────────────────┘
                 └──────────────────────────────────────────────────────┘
```

| Novidade | Documento |
|---|---|
| Research Agent como serviço A2A | [a2a-interoperability.md](a2a-interoperability.md) |
| Eventos SSE e `CryptoReport` | [streaming-structured-output.md](streaming-structured-output.md) |
| Nós `human_review` e `reverify_edit` | [human-in-the-loop.md](human-in-the-loop.md) |
| 409 por thread | [concurrency-policy.md](concurrency-policy.md) |
| Allowlist por agente, guarda de ferramentas, injeção, monitores, auditoria | [security-governance.md](security-governance.md) |

Novos campos de `SupervisorState`: `execution_id`, `delegation` (transporte, `task_id`, `context_id`, erro),
`escalation`, `review`, `pending_edit`, `review_round`. `SUPERVISOR_RECURSION_LIMIT` passou para 28.
`build_supervisor_graph` ganhou `research_runner`, `human_review`, `governance`, `monitor` e `audit`; os padrões
(`local`, `off`) reproduzem o grafo do Stage 2.

## Stage 4: o mesmo grafo no Agent Server

`compile_supervisor` (`wiring.py`) monta o grafo servido tanto pela API quanto pelo LangGraph Agent Server. Com
`platform=True` entram os nós `intake` (lê a pergunta de `messages`, valida e recusa pedidos fora do escopo) e
`close_refused`, e o checkpointer passa a ser o do runtime (PostgreSQL do servidor). Assistants, autorização e
implantação: [deployment-agent-server.md](deployment-agent-server.md).
