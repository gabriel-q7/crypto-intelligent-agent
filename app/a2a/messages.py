"""Payloads A2A entre Supervisor e Research Agent (Stage 3): esquema, limites e (de)codificação.

A mensagem A2A carrega um único ``Part`` com JSON (``media_type="application/json"``):

- pedido: ``ResearchTaskEnvelope`` (``schema="crypto.research_task/v1"``, ids de execução e thread, ``ResearchTask``);
- artefato ``research-result``: ``ResearchResultEnvelope`` (``schema="crypto.research_result/v1"``, ``ResearchResult``).

O JSON vai como texto, e não como ``data`` (``google.protobuf.Value``): o ``Value`` guarda todo número como double
(``1`` volta como ``1.0``), o que mudaria o texto da evidência que a verificação compara. A validação é estrita
dos dois lados (campos extras recusados, tamanhos limitados, ferramentas só da allowlist da pesquisa); payload
inválido é rejeitado pelo servidor e recusado pelo cliente, e vira evento ``invalid_message`` no monitor.
"""

import json
from typing import Literal

from langsmith import traceable
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.governance.policy import AGENT_TOOL_POLICY
from app.graph.multi_agent.contracts import ResearchResult, ResearchTask

TASK_SCHEMA = "crypto.research_task/v1"
RESULT_SCHEMA = "crypto.research_result/v1"
JSON_MEDIA_TYPE = "application/json"
RESULT_ARTIFACT = "research-result"
SKILL_ID = "crypto-market-research"
MAX_PAYLOAD_CHARS = 500_000
ID_PATTERN = r"^[A-Za-z0-9_:\-]{1,120}$"

# Limites do pedido (texto vindo do supervisor, que inclui texto do usuário e do modelo).
TASK_LIMITS = {"query": 1000, "objective": 500, "conversation_context": 2000, "previous_summary": 8000}
LIST_LIMITS = {"constraints": 12, "assets": 10, "revision_instructions": 20, "prior_observations": 80,
               "prior_tools": 40}
# Instruções da verificação citam a alegação e o motivo: podem passar de algumas centenas de caracteres.
ITEM_LIMIT = 1000


class InvalidA2AMessage(ValueError):
    """Payload A2A fora do esquema (pedido ou artefato)."""


class ResearchTaskEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_id: Literal["crypto.research_task/v1"] = Field(alias="schema")
    skill: Literal["crypto-market-research"] = SKILL_ID
    execution_id: str = Field(pattern=ID_PATTERN)
    thread_id: str = Field(pattern=ID_PATTERN)
    task: ResearchTask

    @model_validator(mode="after")
    def _limits(self):
        for name, limit in TASK_LIMITS.items():
            if len(getattr(self.task, name)) > limit:
                raise ValueError(f"task.{name} excede {limit} caracteres")
        for name, limit in LIST_LIMITS.items():
            if len(getattr(self.task, name)) > limit:
                raise ValueError(f"task.{name} excede {limit} itens")
        if any(len(c) > ITEM_LIMIT for c in [*self.task.constraints, *self.task.revision_instructions]):
            raise ValueError(f"instrução/restrição excede {ITEM_LIMIT} caracteres")
        return self


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


@traceable(name="a2a.fit_task", run_type="parser")
def fit_task(task: ResearchTask) -> ResearchTask:
    """Ajusta a tarefa do próprio supervisor aos limites do protocolo antes do envio (o servidor continua recusando
    pedidos fora dos limites, que podem vir de um remetente não confiável). Texto é encurtado; listas guardam os
    primeiros itens (ordem de prioridade definida pelo supervisor)."""
    update: dict = {name: _cut(getattr(task, name), limit) for name, limit in TASK_LIMITS.items()}
    for name, limit in LIST_LIMITS.items():
        update[name] = list(getattr(task, name))[:limit]
    for name in ("constraints", "revision_instructions"):
        update[name] = [_cut(item, ITEM_LIMIT) for item in update[name]]
    return task.model_copy(update=update)


class ResearchResultEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_id: Literal["crypto.research_result/v1"] = Field(alias="schema")
    execution_id: str = Field(pattern=ID_PATTERN)
    result: ResearchResult

    @model_validator(mode="after")
    def _limits(self):
        if len(self.result.summary) > 20000:
            raise ValueError("result.summary excede 20000 caracteres")
        if len(self.result.evidence) > 200 or len(self.result.findings) > 100:
            raise ValueError("result com evidência/achados demais")
        allowed = AGENT_TOOL_POLICY["research"]
        outside = sorted({t.tool for t in self.result.tools_used} - allowed)
        if outside:
            raise ValueError(f"result declara ferramentas fora da allowlist da pesquisa: {outside}")
        return self


def encode(envelope: BaseModel) -> str:
    return envelope.model_dump_json(by_alias=True)


def _decode(text: str, model: type[BaseModel]) -> BaseModel:
    if len(text) > MAX_PAYLOAD_CHARS:
        raise InvalidA2AMessage(f"payload com {len(text)} caracteres (limite {MAX_PAYLOAD_CHARS})")
    try:
        return model.model_validate(json.loads(text))
    except (json.JSONDecodeError, ValidationError, TypeError) as exc:
        raise InvalidA2AMessage(f"payload fora do esquema {model.__name__}: {str(exc)[:300]}") from exc


def json_payload(parts) -> str:
    """Texto do único ``Part`` JSON da mensagem/artefato (``InvalidA2AMessage`` se não houver exatamente um)."""
    found = [p.text for p in parts if p.media_type == JSON_MEDIA_TYPE and p.text]
    if len(found) != 1:
        raise InvalidA2AMessage(f"esperado 1 Part {JSON_MEDIA_TYPE}, recebidos {len(found)}")
    return found[0]


def decode_task(parts) -> ResearchTaskEnvelope:
    return _decode(json_payload(parts), ResearchTaskEnvelope)


def decode_result(parts) -> ResearchResultEnvelope:
    return _decode(json_payload(parts), ResearchResultEnvelope)
