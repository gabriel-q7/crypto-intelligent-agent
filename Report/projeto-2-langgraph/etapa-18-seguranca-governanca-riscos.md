# Etapa 18 — Segurança, governança, monitores, auditoria e avaliação de riscos

| | |
|---|---|
| **Período** | 2026-12-03 a 2026-12-04 (UTC) |
| **Status** | Concluída |
| **Ambiente** | Docker Compose, CPU |

## 1. Objetivo

Menor privilégio, allowlists, validação, limites e timeouts; validação de mensagens A2A; proteção contra prompt
injection; tratamento de evidência sem suporte, contraditória ou desatualizada; monitores em tempo de execução;
fallbacks seguros; auditoria; avaliação de riscos.

## 2. Solução implementada

Pacote [app/governance/](../../app/governance/): `policy.py` (allowlist por agente, `filter_tools`, guarda de
ferramentas com orçamento, timeout, limite de observação; política de escopo), `untrusted.py` (varredura e
delimitação de conteúdo não confiável), `monitor.py` (`RuntimeMonitor`, 9 tipos), `audit.py` (SQLite append-only),
`concurrency.py`, `authorization.py`. `GovernanceSettings` em `app/config.py`; variáveis em `.env.example`.

Referências: [security-governance.md](../../docs/projeto-2-langgraph/security-governance.md),
[risk-assessment.md](../../docs/projeto-2-langgraph/risk-assessment.md).

## 3. Decisões técnicas

| Decisão | Motivo |
|---|---|
| Supervisor e verificação sem ferramentas | Só quem pesquisa precisa de dados externos |
| Violação de guarda vira `ToolMessage` de erro, não exceção | O modelo consegue seguir e explicar a limitação; o monitor registra |
| Recusa de escopo antes do modelo, por regex imperativa | Custo zero e determinístico; evita falsos positivos como "Faça uma análise" |
| Conteúdo externo neutralizado e delimitado, não descartado | A evidência continua útil; instruções embutidas perdem efeito e ficam visíveis ao revisor |
| Auditoria em SQLite separado | Não mexer no esquema do `ConversationStore` do projeto 1 |

## 4. Problemas encontrados

| Problema | Solução |
|---|---|
| Acentos de `[instrução removida]` escapados no JSON da observação quebravam a detecção | `ensure_ascii=False` |
| Campo `security` era removido por `shared_observation` | Incluído em `SHARED_OBSERVATION_KEYS` |
| Edição sem texto gerava 500 | Validador em `ReviewRequest` → 422 |

## 5. Evidências

33 testes em [test_stage3_governance.py](../../tests/unit/test_stage3_governance.py) (allowlist, ferramentas
proibidas, orçamento, timeout, truncamento, injeção, escopo, monitor, auditoria, registro de concorrência,
autorização) + testes de fallback/escopo na API. Execução real: Etapa 19 (recusa de escopo, injeção detectada,
falha de delegação escalada).

## 6. Limitações

Detecção de injeção por padrões; ferramenta que estoura o timeout não é interrompida; auditoria sem assinatura;
sem autenticação entre agentes.
