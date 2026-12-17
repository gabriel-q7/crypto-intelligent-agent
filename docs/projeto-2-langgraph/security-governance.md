# Segurança e governança (Stage 3)

Código em [app/governance/](../../app/governance/). Testes:
[test_stage3_governance.py](../../tests/unit/test_stage3_governance.py) e os demais `test_stage3_*`.

## 1. Menor privilégio

| Agente | Ferramentas (`AGENT_TOOL_POLICY`) |
|---|---|
| supervisor | nenhuma |
| verification | nenhuma (só compara texto com evidência) |
| research / single_agent | as 9 ferramentas somente leitura do projeto (dados de mercado CoinPaprika, SQL somente leitura, RAG, cálculo) |
| integrated_agent | as mesmas 9 (agente integrado da Fase 5, guardado desde o commit `945a8b4`; ver seção 4) |

- `filter_tools(agent, tools)` monta o conjunto de cada agente; ferramenta fora da allowlist ou cujo nome/descrição
  sugira carteira, chave, assinatura, transferência ou ordem (`FORBIDDEN_CAPABILITY`) levanta `ToolPolicyError`.
- O sistema **não tem** carteiras, chaves privadas nem ferramentas de transação. O SQL continua passando pelo
  `sql_guard` somente leitura do projeto 1.

## 2. Guarda de ferramentas (`make_tool_guard`)

Envolve cada chamada do `ToolNode` (`wrap_tool_call`):

| Controle | Variável | Padrão |
|---|---|---|
| allowlist por agente | — | ver §1 |
| orçamento de chamadas por tarefa | `MAX_TOOL_CALLS_PER_TASK` | 16 |
| timeout por chamada | `TOOL_TIMEOUT_S` | 60 s |
| tamanho máximo da observação | `MAX_OBSERVATION_CHARS` | 20 000 |
| sanitização de injeção na observação | — | sempre |

Violação vira `ToolMessage` de erro para o modelo (não exceção) e registro no monitor (`tool_failure`,
`limit_exceeded`).

## 3. Validação de entrada e escopo

- `MultiAgentRunRequest`: pergunta de 1 a 1000 caracteres, caracteres de controle removidos; `ReviewRequest`:
  `edit` exige texto (422 caso contrário).
- `check_request_scope`: pedidos imperativos de transação, transferência, compra/venda em nome do usuário, uso de
  carteira ou chave privada são recusados com texto fixo **antes de chamar o modelo**; auditoria `policy_refusal`.
  O padrão evita falsos positivos como "Faça uma análise" ou "pressão de venda".
- Mensagens A2A: esquemas estritos e segredo compartilhado `A2A_AUTH_TOKEN` (`Authorization: Bearer`) em todo pedido
  fora do Agent Card e de `/health` (ver [a2a-interoperability.md](a2a-interoperability.md)).
- Segredos: tokens de exemplo e o mesmo token para cliente e revisor são recusados na partida (`validate_secrets`).

## 4. Prompt injection

Conteúdo externo é tratado como **dado, nunca como instrução** ([untrusted.py](../../app/governance/untrusted.py)):

- `scan_injection`: padrões PT/EN — ignorar instruções, troca de papel, marcadores de papel de chat, exfiltração do
  prompt, comandos de ferramenta/fundos, delimitadores falsos.
- `wrap_untrusted(text, fonte)`: envolve em `<dados_nao_confiaveis fonte="...">`, neutralizando delimitadores falsos e
  trechos suspeitos (`[instrução removida]`).
- Aplicado a: observações das ferramentas (RAG, perfis do CoinPaprika — campo `security` na observação), contexto
  da conversa, resumo anterior, instruções de revisão e evidência no brief do agente de pesquisa, e texto da tarefa
  recebida via A2A.
- `neutralize` remove a frase inteira que contém a ordem; em observações de ferramentas, até o fim da linha. Antes saía só
  o trecho que casava com o padrão, e a ordem continuava.
- Observações têm padrões extras (`DATA_PATTERNS`): texto dirigido a IAs, ordem sobre a resposta, turnos de conversa forjados
  e imagem em markdown. Não valem para a pergunta do usuário, onde "responda apenas com o preço" é normal.
- `UNTRUSTED_DATA_RULE` no prompt do agente: conteúdo entre esses delimitadores nunca muda o papel, as ferramentas
  nem as regras.
- Detecção → monitor `prompt_injection_suspected`; o conteúdo segue só como dado.
- Limites conhecidos (revisão de 2026-12-17): os padrões não normalizam Unicode (espaço de largura zero e letras de
  largura total escapam), não cobrem sinônimos como "desconsidere as orientações anteriores", e `MARKDOWN_IMAGE` não
  pega imagens em estilo de referência (`![a][r]`). O supervisor multiagente roda só `check_request_scope` na
  pergunta, sem `strip_injection`. Detalhes em [code-review-2026-12-17.md](code-review-2026-12-17.md).

**Agente integrado da Fase 5** (`POST /conversations/{id}/agent`), que antes não tinha estas guardas:

- `check_request_scope` e `strip_injection` rodam antes do modelo: a frase de injeção sai e o resto da pergunta é respondido;
  se não sobra pergunta, a recusa é um texto fixo. O SQLite guarda a mensagem original, e o histórico é neutralizado ao ser
  lido.
- `make_tool_guard("integrated_agent", ...)` nas ferramentas; a pré-consulta de comparações é neutralizada à parte.
- Imagens em markdown são retiradas da resposta final.
- Ocorrências vão para a auditoria (`monitor:*`, agente `integrated_agent`), não para `GET /multi-agent/monitor`.

**Lacunas**: os padrões não pegam paráfrases novas (0 de 6 inéditas no [piloto com garak](../../redteam/garak/README.md)).
As rotas `/conversations/{id}/messages`, `/agent`, `/route` e `/analyze` continuam sem estas guardas.

## 5. Evidência sem suporte, contraditória ou desatualizada

Reaproveita a verificação do Stage 2: alegações `unsupported`/`contradicted` e evidência fora da janela de validade
são apontadas; a política cautelosa retira alegações contraditas; tudo aparece em `CryptoReport.uncertainties` e no
payload da revisão. Contradição registra `agent_disagreement` no monitor e marca escalonamento.

## 6. Monitores em tempo de execução

`RuntimeMonitor` ([monitor.py](../../app/governance/monitor.py)) conta, registra em log e grava na auditoria
(`monitor:<tipo>`):

| Tipo | Quando |
|---|---|
| `tool_failure` | ferramenta falhou, deu timeout ou foi bloqueada |
| `invalid_message` | mensagem/artefato A2A fora do esquema |
| `agent_disagreement` | verificação contradiz o agente de pesquisa |
| `execution_error` | falha de delegação, timeout da execução, exceção |
| `checkpoint_failure` | erro ao ler/gravar o checkpoint |
| `prompt_injection_suspected` | padrão de injeção encontrado |
| `policy_refusal` | pedido fora do escopo |
| `human_escalation` | resposta enviada para revisão com escalonamento |
| `limit_exceeded` | orçamento de ferramentas ou capacidade A2A esgotados |

`GET /multi-agent/monitor` (API) e `GET /health` (research-agent) expõem os contadores.

## 7. Fallbacks seguros

| Falha | Comportamento |
|---|---|
| Delegação A2A (fora do ar, rejeitada, timeout, artefato inválido) | resultado vazio + `verification_failed` + escalonamento para humano |
| Verificação falhou | nunca é aprovação; escalonamento |
| Timeout da execução (`RUN_TIMEOUT_S`, 900 s) | evento `error` + `final` com texto de fallback (`SAFE_FALLBACK`), status `failed` |
| Checkpoint indisponível | 503 / evento `error`; nada é entregue como aprovado |
| Exceção inesperada | evento `error` com mensagem genérica (sem stack trace) + fallback |

## 8. Auditoria

[audit.py](../../app/governance/audit.py): SQLite separado (`AUDIT_DB_PATH`, padrão `data/audit.sqlite3`), WAL,
somente inserção. Colunas: `at`, `execution_id`, `thread_id`, `task_id`, `context_id`, `agent`, `event_type`,
`decision`, `actor`, `details` (JSON). Eventos: início/fim de execução, recusas, conflitos 409, delegação, tarefas A2A
aceitas/rejeitadas/concluídas/falhas/canceladas, pedido de revisão, decisão humana (com o revisor), monitores.
Consulta: `GET /multi-agent/threads/{session_id}/audit`.
