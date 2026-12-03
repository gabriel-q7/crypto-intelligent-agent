# LangGraph × AutoGen para a composição multiagente (Stage 2)

Comparação técnica feita antes de implementar o supervisor hierárquico. **AutoGen não foi implementado nem
instalado.** A comparação geral de orquestradores do projeto 1 (LangChain clássico, LCEL, LangGraph, LlamaIndex)
continua em [../orchestrator-comparison.md](../orchestrator-comparison.md); este documento trata só da escolha para
o Stage 2.

## Contexto da decisão

- O projeto 2 já tem um `StateGraph` explícito (`app/graph/`), `ToolNode` + `tools_condition`, checkpointer SQLite
  por `thread_id`, gestão de histórico, Mem0, verificador NLI local e traces no LangSmith.
- Modelo local pequeno (`gemma4:e2b` no Ollama, CPU). Medições do projeto 1 (Fase 5, seção 5.11) mostraram que ele
  ignora instruções de roteamento: decisões de controle feitas pelo modelo são o ponto fraco.
- Requisitos do Stage 2: supervisor + pesquisa + verificação, contratos estruturados, estado compartilhado ×
  privado, **no máximo uma revisão**, preservar persistência e o caminho de agente único.

## AutoGen: o que entra na comparação

AutoGen (Microsoft), API `autogen-agentchat` (0.4+): agentes (`AssistantAgent`) que trocam mensagens dentro de um
"time" (team). Times relevantes:

- **RoundRobinGroupChat**: agentes falam em ordem fixa, todos veem o histórico comum.
- **SelectorGroupChat**: a cada turno um **modelo escolhe o próximo agente** a falar, a partir dos nomes,
  descrições e do histórico (opcionalmente com `selector_func` em código para sobrepor a escolha). Termina por
  condições (`MaxMessageTermination`, `TextMentionTermination`, …).
- **Swarm** (handoffs entre agentes) e, em versões mais novas, um fluxo em grafo dirigido (`GraphFlow`).
- Estado do time salvo/carregado como dicionário (`save_state`/`load_state`), sem checkpointer plugável por thread.

**Situação do projeto (verificada em 2026-11-28):** o README oficial do AutoGen orienta novos usuários a começar pelo
**Microsoft Agent Framework**; o AutoGen está em **modo de manutenção** (correções de bugs e segurança, sem novos
recursos) desde outubro de 2025, e o Agent Framework 1.0 saiu em abril de 2026. O guia de migração mapeia o
`SelectorGroupChat` para o construtor de group chat do sucessor.

## Comparação por critério

| Critério | LangGraph (como usado aqui) | AutoGen (AgentChat) |
|---|---|---|
| **Controle do fluxo** | Explícito: nós, arestas e arestas condicionais declarados em código. "No máximo uma revisão" é uma aresta condicional com contador no estado (`review` → `request_revision`), testada offline | Implícito no padrão de conversa. Em `SelectorGroupChat` o próximo passo é escolhido por um modelo; limitar a uma revisão exige `selector_func` + condição de término personalizada |
| **Orquestração hierárquica** | Subgrafos: o supervisor é o grafo pai; pesquisa e verificação são grafos compilados chamados de nós do pai (`app/graph/multi_agent/`) | Times aninhados (um time como participante de outro) ou um agente "gerente" no group chat. A hierarquia existe, mas a comunicação continua sendo mensagens de chat |
| **Estado** | Estado tipado (`TypedDict`) por grafo, com redutores. Compartilhado (`SupervisorState`) e privado (`ResearchState`, `VerificationState`) são esquemas diferentes: o privado não chega ao pai porque o nó só devolve o contrato | O estado principal é o **histórico de mensagens comum** do time. Isolar o histórico de um especialista exige times separados ou filtragem própria |
| **Persistência** | Checkpointer por `thread_id` (`SqliteSaver`, já em produção no projeto 2), retomada de turno interrompido, subgrafos com persistência por invocação herdando o checkpointer do pai | `save_state`/`load_state` serializam agentes e time; armazenar, versionar por conversa e retomar no meio de um passo fica com a aplicação |
| **Comunicação entre agentes** | Contratos Pydantic (`ResearchTask`, `ResearchResult`, `VerificationTask`, `VerificationReport`) passados pelo código; o modelo não decide o formato da mensagem entre agentes | Mensagens de chat (texto ou mensagens estruturadas); o conteúdo que um agente vê é o que os outros escreveram no histórico |
| **Colaboração dinâmica** | Menos dinâmica por desenho: a ordem é a do grafo; a dinâmica fica dentro de cada especialista (laço ReAct) | Ponto forte: agentes negociam, o seletor adapta a ordem, novos participantes entram sem redesenhar um grafo |
| **Observabilidade** | Callbacks LangChain → LangSmith já configurado: cada nó, subgrafo (`research_agent`, `verification_agent`, `single_agent`), chamada de modelo e ferramenta vira um span com metadados (`architecture`, `agent`, `attempt`) | Logs de eventos e OpenTelemetry; integração com LangSmith não é nativa |
| **Integração com o projeto** | Zero dependência nova; reaproveita `ToolNode`, `collect_evidence`, `make_agent_node`, `VerificationService`, `make_history_node`, checkpointer e fakes de teste | Dependência nova; ferramentas, verificador, memória e testes teriam de ser adaptados ao modelo de agentes do AutoGen; dois orquestradores no mesmo código |
| **Testabilidade offline** | Nós são funções do estado; grafos rodam com chat roteirizado (`ScriptedToolChat`) — 31 testes do Stage 2 sem modelo | Possível com clientes de modelo falsos, mas o roteamento do `SelectorGroupChat` depende do próprio modelo |
| **Manutenção** | Ativo (langgraph 1.2.20 fixado no projeto) | Modo de manutenção; sucessor é outro framework |

## Group Chat e SelectorGroupChat aplicados a este caso

Um desenho em AutoGen seria um `SelectorGroupChat` com `supervisor`, `research` e `verification`:

1. O seletor (modelo) leria o histórico e escolheria quem fala. Com o `gemma4:e2b`, que já falhava em escolher
   ferramentas por instrução, a ordem pesquisa → verificação → (revisão) → resposta deixaria de ser garantida. Para
   garantir, seria preciso um `selector_func` determinístico — ou seja, reescrever o grafo dentro de uma função.
2. Todos veriam o histórico comum: as chamadas de ferramenta e observações brutas da pesquisa chegariam ao
   verificador e ao supervisor, contra o requisito de estado privado.
3. O limite de uma revisão viraria contagem de mensagens ou texto de término, frágil quando o modelo repete
   palavras-chave.
4. A persistência por conversa já existente (`data/langgraph_checkpoints.sqlite3`) não seria reaproveitada.

O `SelectorGroupChat` faz sentido quando a ordem de colaboração é genuinamente aberta e o modelo é capaz de
escolher bem. Aqui a ordem é fixa pelo protocolo e o modelo é pequeno.

## Decisão: manter LangGraph

1. **Implementação existente:** o agente único já é um `StateGraph`; o supervisor o chama como nó (`single_agent`)
   sem mudança.
2. **Checkpointing:** o supervisor usa o mesmo `SqliteSaver` e o mesmo esquema de threads (`<sessão>:multi_agent`);
   subgrafos com persistência por invocação.
3. **Controle explícito:** protocolo e limite de revisão são arestas e contadores testáveis, não comportamento
   emergente de conversa.
4. **Subgrafos:** fronteira de estado compartilhado × privado garantida pelos esquemas.
5. **Componentes reaproveitáveis:** ferramentas, coleta de evidência, verificador NLI, memória e regras de falha do
   projeto-base entram sem cópia.
6. **LangSmith:** os traces do multiagente saem dos callbacks já configurados.

Custo da decisão: colaboração menos dinâmica que um group chat. Aceitável para este domínio, em que o valor está na
evidência verificável, não na negociação entre agentes.

## Fontes

- README do AutoGen (aviso de manutenção e indicação do Microsoft Agent Framework): <https://github.com/microsoft/autogen>
- Guia de migração AutoGen → Microsoft Agent Framework (mapeamento do `SelectorGroupChat`):
  <https://learn.microsoft.com/agent-framework/migration-guide/from-autogen>
- VentureBeat, "Microsoft retires AutoGen and debuts Agent Framework":
  <https://venturebeat.com/ai/microsoft-retires-autogen-and-debuts-agent-framework-to-unify-and-govern>
- Documentação do AutoGen AgentChat (times `RoundRobinGroupChat`, `SelectorGroupChat`, `Swarm`, estado de times):
  <https://microsoft.github.io/autogen/stable/>
- Documentação do LangGraph (subgrafos, persistência de subgrafos, checkpointers): <https://langchain-ai.github.io/langgraph/>
