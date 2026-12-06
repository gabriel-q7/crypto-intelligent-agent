# Protocolo de cooperação entre agentes (Stage 2)

Como o supervisor, o agente de pesquisa e o agente de verificação trocam informação. Contratos em
[app/graph/multi_agent/contracts.py](../../app/graph/multi_agent/contracts.py); arquitetura em
[multi-agent-architecture.md](multi-agent-architecture.md).

## Princípios

1. **Só contratos atravessam a fronteira.** Cada mensagem entre agentes é um modelo Pydantic validado na entrada e
   na saída do subgrafo. Nenhum agente recebe as mensagens, chamadas de ferramenta ou rascunhos de outro.
2. **Evidência é observação de ferramenta.** Achados citam ids de evidência (`E1`, `E2`…) gerados por
   `build_evidence` sobre as observações reais; texto de agente nunca vira evidência.
3. **O supervisor decide; os especialistas não se chamam entre si.** Toda troca passa pelo supervisor (topologia
   estrela), registrada em `protocol`.
4. **Uma revisão, no máximo.** Problema que sobra depois dela é comunicado ao usuário, não resolvido por invenção.

## Sequência

```text
usuário      supervisor                 pesquisa                    verificação
   │ pergunta    │                         │                            │
   │────────────►│ 1 route (plan)          │                            │
   │             │ 2 research_task ───────►│ ferramentas (privado)      │
   │             │◄─────── 3 research_result                            │
   │             │ 4 verification_task ───────────────────────────────►│ NLI + lógica + idade + lacunas
   │             │◄────────────────────────────────── 5 verification_report
   │             │ review: needs_revision? revisões < 1?                │
   │             │ 6 revision_request ────►│ (tentativa 2: instruções +  │
   │             │ 7 research_task         │  evidência compartilhada)  │
   │             │◄─────── 8 research_result                            │
   │             │ 9 verification_task ───────────────────────────────►│
   │             │◄────────────────────────────────── 10 verification_report
   │             │ compose (melhor tentativa, ressalvas, lacunas)       │
   │◄────────────│ 11 final_response                                    │
```

Passos 6 a 10 só acontecem quando o relatório pede revisão e o limite permite. No caminho simples:
`route` → `single_agent_task` → `single_agent_result` (o grafo ReAct do projeto 2 com sua própria correção única).
Na configuração B (sem verificação): `route` → `research_task` → `research_result` → `final_response`.

## Mensagens

### 1. `Plan` (decisão do supervisor)

| Campo | Exemplo |
|---|---|
| `route` | `delegate` |
| `reasons` | `["multiple_sources"]` |
| `sources` | `["api", "rag"]` |
| `assets` | `["ETH"]` |
| `period_days` | `null` (ou 7, 30… quando há histórico) |

### 2. `ResearchTask` (supervisor → pesquisa)

| Campo | Conteúdo |
|---|---|
| `query` | Pergunta original, sem resumo |
| `objective` | "Reunir evidências para responder à pergunta usando …" (fontes do plano) |
| `constraints` | Fixas: números só de ferramentas com fonte e horário; diferenciar ao vivo × snapshot × documento; sem previsão nem recomendação; declarar o que faltou. Variável: período pedido |
| `assets`, `expected_sources` | Do plano |
| `conversation_context` | Resumo/Mem0 + perguntas e respostas anteriores selecionadas (até 1.500 caracteres) |
| `attempt` | 1 ou 2 |
| Só na revisão: `revision_instructions`, `previous_summary`, `prior_observations`, `prior_tools` | Instruções do relatório, achados anteriores, evidência compartilhada e resumo das ferramentas já usadas |

### 3. `ResearchResult` (pesquisa → supervisor)

`summary`, `findings[]` (`id`, `text`, `kind`, `evidence_ids`), `evidence[]` (observações compartilhadas: `ok`,
`tool`, `data`, `source`, `error`), `sources[]`, `uncertainties[]`, `missing_information[]`, `tools_used[]`
(`tool`, `category`, `ok`, `error_kind`), `llm_calls[]` (custo: nó, latência, tokens), `elapsed_s`.

### 4. `VerificationTask` (supervisor → verificação)

`query`, `attempt`, `summary`, `evidence`, `tools_used`, `research_uncertainties`, `research_missing`. Os achados
são reconstruídos pelo verificador a partir do `summary` (o mesmo extrator de afirmações do projeto-base), para não
depender da atribuição de evidência feita pela própria pesquisa.

### 5. `VerificationReport` (verificação → supervisor)

| Campo | Conteúdo |
|---|---|
| `status` | `verified`, `partially_verified`, `unsupported`, `contradicted`, `verification_failed` (semântica do projeto-base) |
| `supported`, `contradicted`, `unsupported` | `ClaimAssessment` (id, texto, ids de evidência, justificativa) |
| `logical_issues` | Tipo, severidade (`error`/`warning`), descrição |
| `stale_evidence` | Id da evidência, ferramenta, provedor, horário da coleta, idade, motivo |
| `missing_information` | Lacunas declaradas pela pesquisa + ativos da pergunta sem evidência |
| `revision_instructions` | `CORRIJA ou REMOVA` / `QUALIFIQUE ou REMOVA` (com a evidência citada), `CORRIJA`/`REVEJA` (lógica), `COMPLETE`, `ATUALIZE`, `INFORME A DATA` |
| `needs_revision` | Decisão da verificação (ver arquitetura) |
| `result` | `VerificationResult` completo (afirmações com índice da frase, usado na resposta cautelosa) |

### 6. Revisão e decisão final

`review` grava `decision`:

| `needs_revision` | `revision_count` | `decision` | Efeito |
|---|---|---|---|
| não | — | `accept` | `compose` |
| sim | 0 | `revise` | `request_revision` → nova `ResearchTask` (tentativa 2) |
| sim | 1 | `accept_with_uncertainty` | `compose` com a melhor tentativa, ressalvas e lacunas |

## Registro do protocolo

Cada mensagem gera um `ProtocolEvent` (`step`, `sender`, `receiver`, `message`, `attempt`, `summary`), acumulado no
estado do supervisor (zerado a cada turno) e devolvido em `MultiAgentRun.protocol`. Exemplo real (caso injetado da
Etapa 12, configuração C):

```text
supervisor→research:route
supervisor→research:research_task
research→supervisor:research_result
supervisor→verification:verification_task
verification→supervisor:verification_report        status=contradicted, needs_revision=true
supervisor→research:revision_request
supervisor→research:research_task
research→supervisor:research_result
supervisor→verification:verification_task
verification→supervisor:verification_report        status=verified
supervisor→user:final_response                     tentativa 2 de 2
```

## O que não circula

- Mensagens dos especialistas (abertura da tarefa, `AIMessage` com `tool_calls`, `ToolMessage`).
- Argumentos e saídas brutas das ferramentas além da observação compartilhada.
- Contexto de recuperação do RAG (consultas reescritas, distâncias, decisão de reescrita): removido por
  `shared_observation`.
- Raciocínio oculto do modelo: o protocolo carrega achados, evidência e relatórios, não "pensamentos".

Testes: `test_research_keeps_retrieval_context_private`, `test_shared_state_has_no_private_specialist_history`,
`test_delegation_verification_and_one_revision_change_the_final_answer` (sequência e numeração do protocolo),
`test_revision_limit_is_one_and_unresolved_issues_are_communicated` em
[tests/unit/test_multi_agent.py](../../tests/unit/test_multi_agent.py).

## Stage 3: A2A e decisão humana no protocolo

Novas mensagens no registro do protocolo (`ProtocolEvent.message`), na ordem em que aparecem num turno delegado com
transporte A2A e revisão humana:

| Mensagem | De → para | Conteúdo |
|---|---|---|
| `a2a_task_submitted` | supervisor → research | `task_id`, `context_id`, skill |
| `a2a_task_status` | research → supervisor | estado A2A (`working`, ...) e texto público |
| `a2a_artifact` | research → supervisor | artefato `research-result` validado |
| `a2a_task_failed` | research → supervisor | tipo da falha de delegação |
| `human_review_request` | supervisor → human | `review_id`, status, escalonamento |
| `human_decision` | human → supervisor | ação, revisor |
| `edit_verification` | verification → supervisor | resultado da nova verificação da edição |
| `policy_refusal` | supervisor → human | pedido fora do escopo |

`ResearchTask`, `ResearchFinding`, `ResearchResult` e `ToolUse` passaram a usar `extra="forbid"`: o contrato é o
mesmo dentro do processo e no fio A2A ([a2a-interoperability.md](a2a-interoperability.md)). O campo `security` da
observação (resultado da varredura de injeção) passou a circular no estado compartilhado, porque a verificação e o
revisor precisam saber que a evidência continha conteúdo suspeito.
