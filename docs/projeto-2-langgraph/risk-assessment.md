# Avaliação de riscos (Stage 3)

Escopo: o sistema multiagente do projeto 2 exposto pela API (`/multi-agent/...`) e pela interface Streamlit, com o
Research Agent em serviço A2A separado. Cada mitigação aponta para o controle implementado; o que não é mitigado está
em "Risco residual".

## 1. Autonomia × controle humano

| Risco | Mitigação implementada | Risco residual |
|---|---|---|
| Resposta errada entregue sem supervisão | `HITL_MODE=on_risk` (padrão): pausa sempre que há escalonamento ou status diferente de `complete`; `always` disponível para exigir revisor em toda resposta | Respostas `complete` sem alertas saem sem humano (dependem só da verificação automática, que não confere datas no texto); o revisor pode aprovar sem ler |
| Falha tratada como sucesso | Delegação falha, `verification_failed`, timeout → escalonamento; nunca aprovação automática; aprovação de resposta escalada recebe aviso no texto | — |
| Agente agir no mundo | Nenhuma ferramenta de escrita; sem carteiras/chaves/transações; pedidos de transação recusados antes do modelo | Usuário pode interpretar a análise como recomendação; o texto não é aconselhamento financeiro |
| Loops e custo descontrolado | `SUPERVISOR_RECURSION_LIMIT`, revisões limitadas (Stage 2), orçamento de ferramentas, timeouts de ferramenta, tarefa A2A e execução, limite de rodadas de edição | Uma ferramenta que excede o timeout não é morta (thread do executor continua até terminar) |
| Edição humana introduzir erro | Texto editado é verificado contra a evidência; contradições são retiradas e a edição volta para aprovação | A verificação só cobre alegações que ela consegue checar com a evidência coletada |

## 2. Engano entre agentes e conteúdo malicioso

| Risco | Mitigação | Risco residual |
|---|---|---|
| Prompt injection em documento do RAG, perfil de ativo ou histórico | Conteúdo delimitado como dado não confiável, padrões neutralizados, regra no prompt, monitor `prompt_injection_suspected` | Detecção por padrões não pega paráfrases novas; a defesa final é a verificação + revisor |
| Research Agent devolver resultado forjado ou fora do contrato | Esquema estrito do artefato, `execution_id`/`attempt` conferidos, ferramentas declaradas precisam estar na allowlist | Um agente comprometido que siga o esquema ainda pode mentir no texto: a verificação compara com a evidência, mas a evidência vem do mesmo agente |
| Agente impostor | Card validado (skill, interface), `context_id` = `thread_id` | Sem autenticação mútua entre agentes; protegido só pela rede interna do Compose |
| Discordância entre agentes escondida | Verificação independente, `agent_disagreement` no monitor, contradições no payload da revisão e em `uncertainties` | — |
| Vazamento de raciocínio/prompts no stream | `_check_public` recusa chaves privadas nos eventos; teste dedicado | Texto livre da resposta pode citar conteúdo de documentos |

## 3. Accountability

| Pergunta | Onde está a resposta |
|---|---|
| Quem pediu o quê, quando | auditoria `run_started` (thread, execution_id) + histórico da conversa |
| Qual agente fez cada passo | `agent` em cada evento de auditoria e no registro do protocolo; `task_id`/`context_id` da tarefa A2A |
| Por que a resposta saiu assim | `decision_summary` do `CryptoReport`, resumo da verificação, metadados de escalonamento |
| Quem aprovou, rejeitou ou editou | `human_decision` com `actor` = revisor autenticado por token, `decision`, comentário |
| O que deu errado | eventos `monitor:*`, `request_rejected`, `a2a_task_failed`, `run_completed` com status |

Limites: a auditoria é append-only pela API, mas o arquivo SQLite não é assinado nem protegido contra quem tem acesso
ao disco; tokens de revisor são estáticos e compartilhados por ambiente (sem expiração, sem SSO).

## 4. Riscos operacionais

| Risco | Situação |
|---|---|
| Vários workers/réplicas quebram a regra de 409 | Documentado: registro de concorrência em memória, um worker |
| Reinício do research-agent perde tarefas | `InMemoryTaskStore`; supervisor recebe falha tipada e escala |
| Dados de mercado desatualizados | Janela de validade da verificação; evidência antiga vira incerteza |
| Modelo local pequeno (gemma4:e2b) com baixa qualidade | Verificação + revisão humana quando há risco (`HITL_MODE=on_risk`, padrão); `always` exige revisor em toda resposta |

## 5. Riscos encontrados depois do Stage 3

Este documento foi escrito no Stage 3. Depois dele:

- **Agent Server (Stage 4):** três caminhos pelos quais um cliente pulava a revisão humana foram corrigidos em
  2026-12-16 ([deployment-agent-server.md](deployment-agent-server.md), seção 4).
- **Piloto garak:** o agente integrado obedecia a injeções diretas; guardas acrescentadas no commit `945a8b4`
  ([security-governance.md](security-governance.md), seção 4).
- **Revisão do código de 2026-12-17** ([code-review-2026-12-17.md](code-review-2026-12-17.md)): a resposta proposta
  chega ao solicitante antes da decisão do revisor; o serviço A2A e o PostgreSQL não têm autenticação de rede
  adequada; o `.env.example` dava o mesmo token a cliente e revisor. Esses três foram corrigidos no mesmo dia (seção 5
  da revisão); a visibilidade do rascunho continua aberta.
