"""Domain exceptions. The API layer maps these to sanitized HTTP responses."""

from __future__ import annotations


class ForgeError(Exception):
    """Base class for expected, user-reportable errors."""

    status_code = 400
    code = "forge_error"

    def __init__(self, message: str, *, details: dict | None = None):
        super().__init__(message)
        self.message = message
        self.details = details or {}


class ValidationFailed(ForgeError):
    status_code = 422
    code = "validation_failed"


class NotFound(ForgeError):
    status_code = 404
    code = "not_found"


class Forbidden(ForgeError):
    status_code = 403
    code = "forbidden"


class Conflict(ForgeError):
    status_code = 409
    code = "conflict"


class DocumentError(ForgeError):
    status_code = 422
    code = "document_error"


class LLMProviderError(ForgeError):
    """The LLM provider failed after retries (timeout, rate limit, outage)."""

    status_code = 503
    code = "llm_unavailable"


class StructuredOutputError(ForgeError):
    """The model could not produce output matching the required schema."""

    status_code = 502
    code = "malformed_llm_output"


class BudgetExceeded(ForgeError):
    status_code = 429
    code = "budget_exceeded"


class AgentConfigError(ForgeError):
    status_code = 422
    code = "invalid_agent_config"
