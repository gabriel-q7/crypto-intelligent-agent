"""Erros de domínio expostos pela aplicação."""


class AnalysisError(Exception):
    """Base para falhas ao produzir uma análise."""


class AnalysisOutputError(AnalysisError):
    """O modelo respondeu, mas a saída não é JSON válido ou não respeita o schema."""

    def __init__(self, message: str, raw_output: object = None) -> None:
        super().__init__(message)
        self.raw_output = raw_output


class LLMUnavailableError(AnalysisError):
    """Não foi possível comunicar com o Ollama."""


class ConflictError(Exception):
    """Stage 3: pedido incompatível com o estado da thread (HTTP 409). ``code``: ``thread_busy``,
    ``pending_human_review``, ``no_pending_review`` ou ``review_mismatch``."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


class CheckpointUnavailableError(Exception):
    """Stage 3: o estado persistido da thread não pôde ser lido (HTTP 503; monitor ``checkpoint_failure``)."""
