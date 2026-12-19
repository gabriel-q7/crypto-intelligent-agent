# Saída estruturada e streaming SSE (Stage 3)

## 1. Contrato da resposta final

A resposta final do modo multiagente continua sendo um **`CryptoReport`** ([app/schemas/report.py](../../app/schemas/report.py)),
o mesmo contrato do agente integrado. O mapeamento fica em
[app/graph/multi_agent/report.py](../../app/graph/multi_agent/report.py) (`to_crypto_report`):

| `CryptoReport` | Origem |
|---|---|
| `status` | status do turno; resposta rejeitada pelo revisor → `UNAVAILABLE` |
| `answer` | texto entregue (composto, editado e verificado, ou texto fixo de rejeição) |
| `findings` / `data_sources` | evidência do turno |
| `uncertainties` | alegações sem suporte, contraditas ou com evidência desatualizada; motivos de escalonamento |
| `tool_calls` | `tools_used` do agente de pesquisa; a entrada da ferramenta aparece como `(privado do especialista)` |
| `decision_summary` | rota, verificação, revisão humana (`approve por <revisor>`, `dispensada (sem risco detectado)`) |

## 2. Eventos de execução

Modelo `ExecutionEvent` ([events.py](../../app/graph/multi_agent/events.py)):

| Campo | Conteúdo |
|---|---|
| `seq` | ordem do evento na execução |
| `execution_id`, `thread_id` | identificadores da execução e da thread LangGraph |
| `type` | `run_started`, `agent_status`, `progress`, `intermediate_result`, `human_review_required`, `error`, `final` |
| `agent` | `supervisor`, `research`, `verification`, `human` |
| `status`, `message`, `data` | estado público, texto curto, dados estruturados públicos |
| `at` | horário UTC |

Origem dos eventos: os nós chamam `emit(...)`, que escreve no canal `custom` do LangGraph (`get_stream_writer`); fora
de um stream é no-op, então `run_multi_agent` (Stage 2) continua funcionando igual. `stream_multi_agent`
([streaming.py](../../app/graph/multi_agent/streaming.py)) consome `graph.stream(stream_mode=["custom", "updates",
"values"])`, converte a pausa `__interrupt__` em `human_review_required` e, no fim, emite `final` com o
`CryptoReport`, rota, status, revisão humana, escalonamento, delegação (`task_id`, `context_id`, transporte) e o
registro do protocolo.

| Nó | Eventos |
|---|---|
| plan | `agent_status` (rota e motivos) |
| research | `progress` (estados A2A com `task_id`/`context_id`), `intermediate_result` (resumo, nº de achados e fontes) |
| verification | `intermediate_result` (contagem de alegações por status, evidência desatualizada) |
| review / compose | `agent_status` (decisão de revisão, resposta pronta) |
| human_review | `human_review_required` (payload da revisão) |
| serviço | `error` (timeout, falha de checkpoint, exceção) + `final` com fallback seguro |

### O que nunca sai no stream

Mensagens internas dos agentes, prompts, argumentos brutos das ferramentas e raciocínio do modelo. `_check_public`
recusa chaves privadas (`PRIVATE_KEYS`: `messages`, `prompt`, `system_prompt`, `tool_calls`, `args`, `reasoning`,
`thinking`, `retrieval`, `draft_answer`, ...) em `data`; testes `test_events_reject_private_fields` e
`test_stream_emits_public_structured_events_and_a_crypto_report`.

## 3. API SSE

| Método e rota | Uso |
|---|---|
| `POST /multi-agent/threads/{session_id}/runs/stream` | nova pergunta; resposta `text/event-stream` |
| `GET /multi-agent/threads/{session_id}/review` | revisão pendente (404 se não houver) |
| `POST /multi-agent/threads/{session_id}/review` | decisão do revisor (`X-Reviewer-Token`); SSE da execução retomada |
| `GET /multi-agent/threads/{session_id}/audit` | trilha de auditoria da thread |
| `GET /multi-agent/monitor` | contadores do monitor e threads ativas |

Formato de cada evento: `event: <type>`, `id: <seq>`, `data: <ExecutionEvent JSON>` (`fastapi.sse.format_sse_event`
com `StreamingResponse`). O `session_id` é o de uma conversa existente (`POST /conversations`); pergunta e resposta
final ficam gravadas no histórico da conversa.

## 4. Interface Streamlit

Modo da conversa (agente único ou multiagente) no cabeçalho da conversa ([ui/app.py](../../ui/app.py)), não mais na
barra lateral. Durante a execução, o título de `st.status` mostra a etapa atual (supervisor, pesquisa com o número da
tentativa, verificação) e a lista mostra os eventos em português (agente, mensagem, estado, ferramentas, contagens,
tarefa A2A). O registro fica guardado na resposta ("Como os agentes trabalharam"), inclusive o trecho anterior a uma
pausa. No fim, a resposta traz uma linha com situação, rota, decisão humana e tempo; pontos verificados, ressalvas,
fontes e decisões ficam num expander. O aviso de aprovação humana aparece destacado, fora do corpo do texto.

Com revisão pendente (em qualquer modo, desde 2026-12-19), o painel "Preciso da sua decisão" mostra a pergunta de
`review_question`, os trechos que a causaram e as opções, com a recomendada já marcada, mais "Outra instrução para uma
nova pesquisa" quando permitido. A resposta proposta e a edição manual ficam em expanders. A decisão vira uma mensagem
na conversa, e o campo de pergunta fica desabilitado até ela. Pausas gravadas antes de `review_question` recebem uma
pergunta genérica (entregar ou descartar). O cliente ([ui/backend.py](../../ui/backend.py)) traduz 409/401/403 em
mensagens claras.
O caminho original do agente integrado não mudou.
