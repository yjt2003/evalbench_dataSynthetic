"""Local planning limits. No provider client or credential access."""
import re
import time
from importlib.metadata import version

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .experiment import UniqueLoader, now

MAX_LLM_CALLS = 4
MODEL_ID = r"^[a-zA-Z0-9][a-zA-Z0-9_./:-]{0,159}$"
SECRET = re.compile(
    r"(?i)(?:\b(?:sk-|AIza)[\w-]{12,}|bearer\s+\S+|(?:api[_-]?key|password|token)\s*[:=]"
    r"|-----BEGIN [\w ]*PRIVATE KEY-----)"
)


class Limits(BaseModel):
    """Owner-supplied upper rate for both input and output, in USD per million."""
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)
    model: str = Field(pattern=MODEL_ID)
    max_calls: int = Field(default=4, ge=1, le=MAX_LLM_CALLS)
    max_output_tokens: int = Field(default=512, ge=1, le=2048)
    max_total_tokens: int = Field(default=24000, ge=1, le=100000)
    timeout_seconds: float = Field(default=60, gt=0, le=300)
    usd_per_million: float = Field(gt=0)
    max_usd: float = Field(gt=0)

    @model_validator(mode="after")
    def validate_budget(self):
        if SECRET.search(self.model):
            raise ValueError("invalid model identifier")
        if self.max_output_tokens >= self.max_total_tokens:
            raise ValueError("no room for input tokens")
        if self.max_total_tokens * self.usd_per_million > self.max_usd * 1_000_000:
            raise ValueError("total token allowance exceeds configured spending estimate")
        return self

    @classmethod
    def load(cls, path):
        return cls.model_validate(yaml.load(path.read_text(encoding="utf8"), Loader=UniqueLoader))


class StopPlanning(RuntimeError):
    """A controlled stop with a non-sensitive public reason."""


def preflight(request, model, limits):
    if not request.strip() or len(request.encode()) > 4096:
        raise StopPlanning("INVALID_REQUEST_SIZE")
    if SECRET.search(request) or SECRET.search(model):
        raise StopPlanning("SENSITIVE_INPUT")
    if model != limits.model:
        raise StopPlanning("MODEL_MISMATCH")


def reason(exc):
    if isinstance(exc, StopPlanning):
        return str(exc)
    if isinstance(exc, TimeoutError):
        return "TIMEOUT"
    if str(exc) == "LlmCallsLimitExceededError":
        return "CALL_LIMIT"
    code = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    if code == 429:
        return "RATE_LIMIT"
    if code in (401, 403):
        return "AUTH"
    if isinstance(code, int) and 500 <= code < 600:
        return "PROVIDER"
    if isinstance(exc, ConnectionError):
        return "CONNECTION"
    if isinstance(exc, ValueError):
        return "INVALID_PROPOSAL"
    return "UNKNOWN"


class Meter:
    """Observe ADK calls without retaining user, tool or provider message bodies."""
    def __init__(self, limits, require_usage):
        self.limits = limits
        self.require_usage = require_usage
        self.calls = []
        self.used = 0
        self.blocked = None
        self.start = time.perf_counter()

    def stop(self, code):
        # ADK may wrap callback failures in an event containing just the class name.
        self.blocked = code
        raise StopPlanning(code)

    def before(self, callback_context, llm_request):
        if len(self.calls) >= self.limits.max_calls:
            self.stop("CALL_LIMIT")
        llm_request.config.max_output_tokens = self.limits.max_output_tokens
        # Byte count is a conservative planning estimate, not provider tokenization.
        size = len(llm_request.model_dump_json(
            include={"contents", "config"}, exclude_none=True).encode())
        if self.used + size + self.limits.max_output_tokens > self.limits.max_total_tokens:
            self.stop("TOKEN_RESERVATION")
        self.sent = time.perf_counter()
        self.calls.append(dict(started=now(), request_bytes=size))

    def after(self, callback_context, llm_response):
        call = self.calls[-1]
        call["elapsed_ms"] = round((time.perf_counter() - self.sent) * 1000, 2)
        if llm_response.error_code:
            code = str(llm_response.error_code).upper()
            self.stop({"429": "RATE_LIMIT", "RESOURCE_EXHAUSTED": "RATE_LIMIT",
                                "401": "AUTH", "403": "AUTH", "PERMISSION_DENIED": "AUTH"}
                               .get(code, "PROVIDER"))
        if (llm_response.model_version and re.fullmatch(MODEL_ID, llm_response.model_version)
                and not SECRET.search(llm_response.model_version)):
            call["model_version"] = llm_response.model_version
        usage = llm_response.usage_metadata
        count = usage.total_token_count if usage else None
        call["tokens"] = count
        if not isinstance(count, int) or count < 1:
            if self.require_usage:
                self.stop("MISSING_USAGE")
            return
        self.used += count
        if self.used > self.limits.max_total_tokens:
            self.stop("TOKEN_LIMIT")

    def on_error(self, callback_context, llm_request, error):
        if not self.blocked:
            self.blocked = reason(error)

    def summary(self):
        complete = all(call.get("tokens") for call in self.calls)
        return dict(limits=self.limits.model_dump(), calls=self.calls, adk=version("google-adk"),
                    elapsed_ms=round((time.perf_counter() - self.start) * 1000, 2),
                    reported_tokens=self.used, usage_complete=complete,
                    estimated_usd=self.used * self.limits.usd_per_million / 1e6 if complete else None)
