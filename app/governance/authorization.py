"""Autorização de decisões humanas (Stage 3): só revisores cadastrados aprovam, rejeitam ou editam.

O revisor se identifica pelo cabeçalho ``X-Reviewer-Token``; o token é comparado em tempo constante com os
cadastrados em ``REVIEWER_TOKENS`` (``revisor:token``). A identidade resolvida (nunca o token) vai para o
checkpoint e para a auditoria. Sem revisores cadastrados, toda decisão é recusada (falha fechada).
"""

import hmac

from app.config import GovernanceSettings


class ReviewerAuthError(PermissionError):
    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code


class ReviewerAuthorizer:
    def __init__(self, reviewers: dict[str, str]) -> None:
        self._reviewers = dict(reviewers)

    @classmethod
    def from_settings(cls, settings: GovernanceSettings) -> "ReviewerAuthorizer":
        return cls(settings.reviewers())

    def authenticate(self, token: str | None) -> str:
        """Identidade do revisor ou ``ReviewerAuthError`` (401 sem token, 403 token desconhecido)."""
        if not token:
            raise ReviewerAuthError("cabeçalho X-Reviewer-Token ausente", 401)
        found = None
        for known, reviewer in self._reviewers.items():
            if hmac.compare_digest(known.encode(), token.encode()):
                found = reviewer
        if found is None:
            raise ReviewerAuthError("revisor não autorizado", 403)
        return found
