from __future__ import annotations

from enum import StrEnum


class EndpointType(StrEnum):
    HTTP = "http"


class AdapterType(StrEnum):
    OPENAI_RESPONSES = "openai_responses"
    ANTHROPIC_MESSAGES = "anthropic_messages"


class ThinkingLevel(StrEnum):
    NONE = "none"
    MINIMAL = "minimal"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    XHIGH = "xhigh"
    MAX = "max"
    PERSISTENT = "persistent"


class PriceType(StrEnum):
    REFERENCE = "reference"
    CUSTOM = "custom"
