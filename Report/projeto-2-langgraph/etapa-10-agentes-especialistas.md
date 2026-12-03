# Etapa 10 — Agentes especialistas: pesquisa e verificação

| | |
|---|---|
| **Período** | 2026-11-28 a 2026-11-28 |
| **Status** | Concluída |
| **Ambiente** | Docker Compose, CPU; Ollama `gemma4:e2b` |
| **Versões** | langgraph 1.2.20, langgraph-prebuilt 1.1.1, langchain-core 1.7.6 |

## 1. Objetivo

Dois subgrafos especialistas com entrada e saída estruturadas, reaproveitando ferramentas, evidência e verificador do
projeto-base, com estado interno que não vaza para quem os chama.

## 2. Escopo

- **Dentro:** contratos (`contracts.py`), agente de pesquisa (`research.py`), agente de verificação
  (`verification.py`), configuração (`GraphSettings`), testes offline.
- **Fora:** supervisor e protocolo completo (Etapa 11); execuções reais comparativas (Etapa 12).

## 3. Solução implementada

Referência: [docs/projeto-2-langgraph/multi-agent-architecture.md](../../docs/projeto-2-langgraph/multi-agent-architecture.md).

| Arquivo | Mudança |
|---|---|
| [app/graph/multi_agent/contracts.py](../../app/graph/multi_agent/contracts.py) | Novo: `ResearchTask`, `ResearchResult`, `ResearchFinding`, `ToolUse`, `VerificationTask`, `VerificationReport`, `ClaimAssessment`, `LogicIssue`, `StaleEvidence`, `Plan`, `ProtocolEvent`, `shared_observation` |
| [app/graph/multi_agent/research.py](../../app/graph/multi_agent/research.py) | Novo: `ResearchState`, `research_brief`, nós `receive_task` / `compile_findings`, `build_research_graph`, `run_research` |
| [app/graph/multi_agent/verification.py](../../app/graph/multi_agent/verification.py) | Novo: `VerificationState`, `stale_evidence`, nós `receive_findings` / `check_claims` / `assess_evidence` / `compose_report`, `build_verification_graph`, `run_verification` |
| [app/config.py](../../app/config.py), `.env.example` | `GRAPH_MULTI_AGENT_MAX_REVISIONS` (0–1), `GRAPH_MULTI_AGENT_LIVE_MAX_AGE_MINUTES` (60), `GRAPH_MULTI_AGENT_SNAPSHOT_MAX_AGE_HOURS` (24) |

Pesquisa: `START → receive_task → [prefetch] → researcher ⇄ tools → collect_evidence → compile_findings → END`.
Verificação: `START → receive_findings → check_claims → assess_evidence → compose_report → END`.

Nenhum arquivo do projeto 1 nem dos grafos ReAct/Reflexion mudou nesta etapa.

## 4. Decisões técnicas

| Decisão | Alternativas consideradas | Motivo |
|---|---|---|
| Pesquisa = laço ReAct do projeto 2 com prompt de papel acrescentado | Agente novo com ferramentas próprias; `create_agent` | Requisito de não duplicar ferramentas; mesmo `ToolNode`, mesma evidência, mesmos dublês de teste |
| Achados, evidência, incertezas e lacunas montados **por código** (`compile_findings`) | Pedir ao modelo um JSON `ResearchResult` | O `gemma4:e2b` com tool calling não é confiável em JSON longo; o modelo redige, o código estrutura a partir das observações reais |
| Achados = `extract_claims` do verificador sobre o texto, com ids de evidência candidatos (`select_evidence`) | Frases livres | Mesma unidade que o verificador julga; o supervisor vê de onde cada achado deveria vir |
| Contexto de recuperação do RAG removido da evidência compartilhada (`shared_observation`) | Repassar a observação inteira | Requisito de estado privado: consultas reescritas e distâncias são internas da pesquisa |
| Revisão recebe a evidência da tentativa anterior como texto na abertura e não refaz a pré-consulta | Reexecutar as ferramentas; reconstruir `ToolMessage`s | Evita chamadas repetidas; a evidência anterior entra na nova `ResearchResult` sem duplicar passos da trajetória |
| Verificação = `VerificationService.verify` inteiro num nó | Quebrar NLI e coerência em nós usando métodos privados do serviço | Reaproveita sem mudar o projeto-base; os nós próprios cobrem o que ele não faz (idade, lacunas, relatório) |
| Idade da evidência só pede revisão para dado **ao vivo** em pergunta sobre valor **atual** | Toda evidência antiga pede revisão | Snapshot antigo é esperado em "compare com o último snapshot"; ali vira instrução "informe a data", não revisão |
| `verification_failed` nunca pede revisão | Revisar mesmo assim | Sem verificação não há o que corrigir; a política do projeto-base já marca a resposta como não verificada |
| Subgrafos compilados sem checkpointer | `checkpointer=True` (por thread) | Enunciado: persistência por invocação no início; estado privado não acumula entre turnos |

## 5. Problemas encontrados e como foram resolvidos

### 5.1 Pesquisa copiava o título do papel ("ACHADOS:")

- **Sintoma:** no primeiro teste real (caso injetado), o resumo da revisão começava com a linha `ACHADOS:`, que ia
  parar na resposta ao usuário.
- **Causa:** o prompt de papel dizia "Escreva os ACHADOS"; o modelo de 2B reproduziu como cabeçalho.
- **Correção:** prompt reescrito ("escreva os achados direto, sem título") e remoção determinística de um título
  `achados:`/`findings:` inicial (`HEADER`). Teste `test_research_drops_a_copied_section_title`.

### 5.2 Regex de "análise" sem acento

Detectado pelo teste de roteamento (Etapa 11): `analis` não casava "análise". Corrigido para `an[aá]lis`.

## 6. Evidências e métricas

Testes offline em [tests/unit/test_multi_agent.py](../../tests/unit/test_multi_agent.py) para os especialistas:

| Teste | O que prova |
|---|---|
| `test_research_graph_structure_is_explicit`, `test_verification_graph_structure_is_explicit` | Nós e arestas declarados (condicionais onde há decisão) |
| `test_research_returns_structured_findings_evidence_and_sources` | Contrato completo: achados com evidência candidata, evidência, fontes, ferramentas, custo |
| `test_research_reports_uncertainties_and_missing_information` | Falha de ferramenta e frase de limitação viram incerteza; regra de histórico do projeto-base e ativo sem evidência viram lacuna |
| `test_research_keeps_retrieval_context_private` | `retrieval` e ids de chamada não saem do subgrafo |
| `test_research_revision_reuses_shared_evidence_without_prefetch_or_repeated_calls` | Revisão sem pré-consulta e sem nova chamada; instruções e evidência na abertura |
| `test_verification_reports_contradicted_claims_with_revision_instructions` | Reaproveita o `VerificationService`; contradição → `needs_revision` + `CORRIJA` |
| `test_verification_accepts_a_verified_answer` | Verificada → sem revisão |
| `test_verification_flags_stale_live_evidence_for_a_current_question` | Dado ao vivo de 129 min em pergunta "atual" → revisão; sem "atual" → só informação |
| `test_verification_reports_missing_evidence_and_uncovered_assets` | Lacunas da pesquisa + ativo sem evidência |
| `test_verification_failure_never_requests_a_revision` | Falha de verificação não gera revisão |

Execução real dos especialistas (dentro do supervisor) e compatibilidade com o tool calling do `gemma4:e2b`: Etapa 12.

## 7. Limitações conhecidas

1. Atribuição de evidência dos achados é por relevância lexical/numérica (`select_evidence`), não semântica: serve de
   pista, quem decide é a verificação.
2. Incertezas por frase de limitação usam a regex `LIMITATION` do projeto-base ("apenas", "somente" também casam):
   pode marcar uma frase factual como incerteza.
3. Idade da evidência depende do horário informado pela fonte (`source_updated_at`); fonte sem horário não é avaliada.

## 8. Aprendizados

- Fazer o modelo redigir e o código estruturar evita o ponto mais frágil do modelo pequeno (JSON longo) sem perder o
  contrato estruturado.

## 9. Pendências e insumos para a próxima etapa

Supervisor: roteamento, chamada dos subgrafos como nós, revisão limitada, composição final e persistência.
