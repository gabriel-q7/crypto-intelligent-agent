"""Contratos estruturados entre o supervisor e os especialistas (Stage 2, multiagente).

Toda comunicação entre agentes passa por estes modelos, serializados como dicts no estado do supervisor (o estado
vai para o checkpoint). Nenhum agente recebe o histórico de mensagens de outro: o supervisor entrega uma tarefa e
recebe um resultado, os dois validados aqui.

| Mensagem | De → para | Conteúdo |
|---|---|---|
| ``ResearchTask`` | supervisor → pesquisa | pergunta, objetivo, restrições, ativos, fontes esperadas, contexto da conversa; na revisão, instruções, achados e evidência da tentativa anterior |
| ``ResearchResult`` | pesquisa → supervisor | achados (com ids de evidência candidatos), evidência compartilhada, fontes, incertezas, informação faltante, resumo das ferramentas usadas |
| ``VerificationTask`` | supervisor → verificação | pergunta, achados e evidência da pesquisa, incertezas e lacunas declaradas |
| ``VerificationReport`` | verificação → supervisor | afirmações sustentadas/contraditas/não sustentadas, achados lógicos, evidência possivelmente desatualizada, lacunas, instruções de revisão e a decisão ``needs_revision`` |
| ``ProtocolEvent`` | registro do supervisor | uma linha por mensagem trocada (quem, para quem, tipo, resumo) |
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SourceKind = Literal["api", "history", "sql", "rag"]
Route = Literal["direct", "delegate"]

# Chaves da observação que podem sair do agente de pesquisa. O resto (ex.: ``retrieval``: consultas reescritas,
# distâncias, decisão do Retrieval Agent) é contexto de recuperação privado do especialista. ``security`` (Stage 3)
# é a marca de suspeita de prompt injection posta pela guarda de ferramentas: precisa chegar ao supervisor.
SHARED_OBSERVATION_KEYS = ("ok", "tool", "data", "source", "error", "security")
# Instrução de revisão escrita (ou escolhida) pelo revisor humano: a pesquisa a mostra em seção própria.
HUMAN_REQUEST_PREFIX = "pedido do revisor humano: "


def shared_observation(observation: dict) -> dict:
    """Observação de ferramenta no formato compartilhado: dado + proveniência, sem o contexto interno."""
    return {k: observation[k] for k in SHARED_OBSERVATION_KEYS if k in observation}


class ToolUse(BaseModel):
    """Resumo de uma chamada de ferramenta (sem argumentos nem saída: esses ficam no estado privado)."""

    model_config = ConfigDict(extra="forbid")

    tool: str
    category: str
    ok: bool
    error_kind: str | None = None


class Plan(BaseModel):
    """Decisão do supervisor sobre a pergunta (``plan_request``)."""

    route: Route
    reasons: list[str] = []
    sources: list[SourceKind] = []
    assets: list[str] = []
    period_days: int | None = None


class ResearchTask(BaseModel):
    # Stage 3: o contrato cruza processos (A2A); campo desconhecido é erro de esquema, não é ignorado.
    model_config = ConfigDict(extra="forbid")

    query: str = Field(description="Pergunta original do usuário, sem resumo.")
    objective: str
    constraints: list[str] = []
    assets: list[str] = []
    expected_sources: list[SourceKind] = []
    conversation_context: str = Field(default="", description="Resumo/memórias e turnos anteriores relevantes (texto).")
    attempt: int = Field(default=1, ge=1)
    revision_instructions: list[str] = []
    previous_summary: str = ""
    prior_observations: list[dict] = Field(default=[], description="Evidência compartilhada da tentativa anterior.")
    prior_tools: list[ToolUse] = []


class ResearchFinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    text: str
    kind: Literal["numeric", "conceptual", "conclusion"]
    evidence_ids: list[str] = Field(default=[], description="Evidências candidatas (seleção por relevância).")


class ResearchResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    attempt: int
    summary: str = Field(description="Achados redigidos pelo agente de pesquisa (texto entregável).")
    findings: list[ResearchFinding] = []
    evidence: list[dict] = Field(default=[], description="Observações compartilhadas (tentativas anteriores + esta).")
    sources: list[dict] = []
    uncertainties: list[str] = []
    missing_information: list[str] = []
    tools_used: list[ToolUse] = Field(default=[], description="Ferramentas de todas as tentativas, na ordem.")
    llm_calls: list[dict] = []
    elapsed_s: float = 0.0


class VerificationTask(BaseModel):
    query: str
    attempt: int = 1
    summary: str
    evidence: list[dict] = []
    tools_used: list[ToolUse] = []
    research_uncertainties: list[str] = []
    research_missing: list[str] = []


class ClaimAssessment(BaseModel):
    id: str
    text: str
    evidence_ids: list[str] = []
    rationale: str = ""


class LogicIssue(BaseModel):
    kind: str
    severity: Literal["error", "warning"]
    description: str


class StaleEvidence(BaseModel):
    evidence_id: str
    tool: str
    provider: str | None = None
    collected_at: str
    age_minutes: int
    reason: str


class VerificationReport(BaseModel):
    attempt: int
    status: str
    supported: list[ClaimAssessment] = []
    contradicted: list[ClaimAssessment] = []
    unsupported: list[ClaimAssessment] = []
    logical_issues: list[LogicIssue] = []
    stale_evidence: list[StaleEvidence] = []
    missing_information: list[str] = []
    revision_instructions: list[str] = []
    needs_revision: bool = False
    verifier_errors: list[str] = []
    result: dict = Field(default={}, description="VerificationResult completo (claims com índice da frase).")
    elapsed_s: float = 0.0

    def summary(self) -> dict:
        return {"status": self.status, "supported": len(self.supported), "contradicted": len(self.contradicted),
                "unsupported": len(self.unsupported),
                "logical_errors": sum(i.severity == "error" for i in self.logical_issues),
                "stale": len(self.stale_evidence), "missing": len(self.missing_information),
                "needs_revision": self.needs_revision}


class ProtocolEvent(BaseModel):
    step: int
    sender: Literal["supervisor", "research", "verification", "single_agent", "human"]
    receiver: Literal["supervisor", "research", "verification", "single_agent", "user", "human"]
    # Stage 3: mensagens A2A (tarefa remota) e da revisão humana.
    message: Literal["route", "research_task", "research_result", "verification_task", "verification_report",
                     "revision_request", "single_agent_task", "single_agent_result", "final_response",
                     "a2a_task_submitted", "a2a_task_status", "a2a_artifact", "a2a_task_failed",
                     "human_review_request", "human_decision", "edit_verification", "policy_refusal"]
    attempt: int = 1
    summary: str
