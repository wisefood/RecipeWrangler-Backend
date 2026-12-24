import logging
import logging.config
import os
import re
from urllib.parse import parse_qsl, urlencode

from . import obs_context  # noqa: F401 — referenced by dictConfig

#: Query parameters whose values are health or profile data (GDPR Art. 9:
#: allergies and diets). The access log keeps the parameter, not the value.
SENSITIVE_QUERY_KEYS = frozenset({
    "allergens", "allergies", "exclude_allergens", "diet", "diet_tags", "require_diet_tags",
})

_PATH_WITH_QUERY = re.compile(r"^(?P<path>[^?\s]*)\?(?P<query>\S*)$")


def redact_query(path: str) -> str:
    """``/x?allergens=milk&region=IE`` -> ``/x?allergens=[redacted]&region=IE``."""
    match = _PATH_WITH_QUERY.match(path or "")
    if not match:
        return path
    try:
        pairs = parse_qsl(match.group("query"), keep_blank_values=True)
    except ValueError:
        return match.group("path") + "?[redacted]"
    cleaned = [(k, "[redacted]" if k.lower() in SENSITIVE_QUERY_KEYS else v) for k, v in pairs]
    return f"{match.group('path')}?{urlencode(cleaned, safe='[]/,:')}"


class RedactAccessLogFilter(logging.Filter):
    """Uvicorn's access log records the full query string; take allergens and diets out (RW-10).

    The access record's args are ``(client, method, full_path, http_version, status)``.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str) and "?" in args[2]:
            record.args = args[:2] + (redact_query(args[2]),) + args[3:]
        return True

_override = os.getenv("FASTAPI_DEBUG", "false").lower() in ["true", "1", "yes"]


def override_level(level: str):
    global _override
    if _override:
        return "DEBUG"
    return level


def log_format() -> str:
    """`json` emits one object per line and preserves `extra={...}` fields the
    text formatter silently drops. Default stays `text`."""
    return (os.getenv("LOG_FORMAT", "text") or "text").strip().lower()


def configure():
    _json = log_format() == "json"
    logging.config.dictConfig(
        {
            "version": 1,
            "disable_existing_loggers": False,
            "formatters": {
                "json": {"()": "recipe_wrangler.api.obs_context.JsonFormatter"},
                "standard": {
                    "()": "recipe_wrangler.api.obs_context.ContextTextFormatter",
                    "format": "[%(asctime)s] %(name)s - %(levelname)s - [%(request_id)s] %(message)s",
                    "datefmt": "%Y-%m-%d %H:%M:%S",
                },
                "simple": {"format": "%(name)s:%(levelname)s:%(message)s"},
                "uvicorn": {
                    "()": "recipe_wrangler.api.obs_context.ContextTextFormatter",
                    "format": "%(levelname)s: [%(request_id)s] %(message)s",
                },
            },
            "filters": {
                "redact_access": {"()": "recipe_wrangler.api.logsys.RedactAccessLogFilter"},
            },
            "handlers": {
                "default": {
                    "class": "logging.StreamHandler",
                    "level": override_level("INFO"),
                    "formatter": "json" if _json else "standard",
                    "stream": "ext://sys.stdout",
                },
                "uvicorn_access": {
                    "class": "logging.StreamHandler",
                    "level": "INFO",
                    "formatter": "json" if _json else "uvicorn",
                    "filters": ["redact_access"],
                    "stream": "ext://sys.stdout",
                },
                "uvicorn_error": {
                    "class": "logging.StreamHandler",
                    "level": "INFO",
                    "formatter": "json" if _json else "standard",
                    "stream": "ext://sys.stderr",
                },
            },
            "root": {
                "level": override_level("INFO"),
                "handlers": ["default"],
            },
            "loggers": {
                "uvicorn": {
                    "level": override_level("INFO"),
                    "handlers": ["uvicorn_error"],
                    "propagate": False,
                },
                "uvicorn.access": {
                    "level": override_level("INFO"),
                    "handlers": ["uvicorn_access"],
                    "propagate": False,
                },
                "uvicorn.error": {
                    "level": override_level("INFO"),
                    "handlers": ["uvicorn_error"],
                    "propagate": False,
                },
                "httpx": {"level": override_level("WARNING"), "propagate": False},
                "urllib3": {"level": override_level("WARNING"), "propagate": False},
                "fastapi": {"level": override_level("INFO"), "propagate": True},
            },
        }
    )