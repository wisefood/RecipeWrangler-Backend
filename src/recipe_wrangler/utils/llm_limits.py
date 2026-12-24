"""Timeouts and retries for every model client built on the request path (RW-7).

The Groq and OpenAI-compatible clients were built with no timeout (the SDK
default is 60 s) and two retries, so one slow provider held a worker for
minutes, long after the gateway had answered the user with a timeout.

- ``RW_LLM_TIMEOUT_S``   seconds per attempt (default 30)
- ``RW_LLM_MAX_RETRIES`` retries after the first attempt (default 1)

Batch scripts that want the old patience set them in their environment.
"""

from __future__ import annotations

import math
import os


def llm_timeout() -> float:
    try:
        value = float(os.getenv("RW_LLM_TIMEOUT_S", "30"))
    except ValueError:
        return 30.0
    return value if math.isfinite(value) and value > 0 else 30.0


def llm_max_retries() -> int:
    try:
        return max(0, int(os.getenv("RW_LLM_MAX_RETRIES", "1")))
    except ValueError:
        return 1
