"""
Request IDs, log formatting (text or JSON) and in-process Prometheus metrics.

Kept free of Flask imports, so tests (and gunicorn.conf.py) can use the pieces on their own.
"""

import json
import logging
import re
import threading
import time
import uuid
from contextvars import ContextVar
from typing import Dict, Mapping, Optional, Tuple, Union

from werkzeug.datastructures import Headers

# Incoming IDs (X-Request-ID from a caller, or Cloudflare's Cf-Ray) are reused only when they
# are short and plain, so they are safe to echo in a header and to write to logs.
_REQUEST_ID_PATTERN = re.compile(r"[A-Za-z0-9._-]{1,64}")
request_id_var: ContextVar[str] = ContextVar("request_id", default="-")


# A plain dict (tests, gunicorn) or the request's werkzeug Headers
HeaderLookup = Union[Mapping[str, str], Headers]


TEXT_FORMAT = "%(asctime)s - %(name)s - %(levelname)s - [%(request_id)s] %(message)s"


def choose_request_id(headers: HeaderLookup) -> str:
    """The caller's X-Request-ID or Cloudflare's Cf-Ray when well-formed, else a new one."""
    for name in ("X-Request-ID", "Cf-Ray"):
        value = headers.get(name, "")
        if _REQUEST_ID_PATTERN.fullmatch(value):
            return value
    return uuid.uuid4().hex


class RequestIdFilter(logging.Filter):
    """Adds `request_id` to every record (``-`` outside a request)."""

    def filter(self, record: logging.LogRecord) -> bool:
        """Attach the current request ID; never drops a record."""
        record.request_id = request_id_var.get()
        return True


class JsonFormatter(logging.Formatter):
    """One JSON object per line, for Loki / Superset / any log shipper."""

    def format(self, record: logging.LogRecord) -> str:
        """Serialise the record; json.dumps escapes CR/LF, so lines cannot be forged."""
        entry = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "request_id": getattr(record, "request_id", "-"),
            "msg": record.getMessage(),
        }
        if record.exc_info:
            entry["exc"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False)


def configure_logging(log_format: str) -> None:
    """Root logging for the app: ``json`` or ``text`` (default), both with request IDs."""
    handler = logging.StreamHandler()
    handler.addFilter(RequestIdFilter())
    if log_format == "json":
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(logging.Formatter(TEXT_FORMAT))
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(logging.INFO)


def is_proxied(headers: HeaderLookup) -> bool:
    """
    Whether the request came through a reverse proxy (Cloudflare Tunnel, nginx ...).

    Proxies add these headers and clients cannot strip them, so a request without them came
    straight to the container port, which compose publishes on 127.0.0.1 only (or not at
    all). Used to keep /metrics (and, optionally, /sign) internal.
    """
    return any(headers.get(h) for h in ("Cf-Connecting-Ip", "X-Forwarded-For", "Forwarded"))


class Metrics:
    """
    Minimal Prometheus counters, per process (the service runs one gunicorn worker).

    No client library: the text exposition format for a few counters is a dozen lines.
    """

    def __init__(self) -> None:
        """Start empty; `started` feeds the process start-time gauge."""
        self._lock = threading.Lock()
        self.requests: Dict[Tuple[str, str], int] = {}
        self.render_seconds: Dict[str, Tuple[int, float]] = {}
        self.started = time.time()

    def count_request(self, endpoint: str, status: int) -> None:
        """Count one finished request."""
        key = (endpoint, str(status))
        with self._lock:
            self.requests[key] = self.requests.get(key, 0) + 1

    def observe_render(self, kind: str, seconds: float) -> None:
        """Add one render duration for a code type."""
        with self._lock:
            count, total = self.render_seconds.get(kind, (0, 0.0))
            self.render_seconds[kind] = (count + 1, total + seconds)

    def render_text(self, version: str, rate_limit: Optional[str]) -> str:
        """Prometheus text exposition format 0.0.4."""
        lines = [
            "# HELP qr_build_info Service version and configured rate limit.",
            "# TYPE qr_build_info gauge",
            f'qr_build_info{{version="{version}",rate_limit="{rate_limit or "disabled"}"}} 1',
            "# HELP qr_process_start_time_seconds Start time of the worker process.",
            "# TYPE qr_process_start_time_seconds gauge",
            f"qr_process_start_time_seconds {self.started:.0f}",
            "# HELP qr_http_requests_total Finished HTTP requests by endpoint and status.",
            "# TYPE qr_http_requests_total counter",
        ]
        with self._lock:
            requests = sorted(self.requests.items())
            renders = sorted(self.render_seconds.items())
        for (endpoint, status), value in requests:
            lines.append(
                f'qr_http_requests_total{{endpoint="{endpoint}",status="{status}"}} {value}'
            )
        lines += [
            "# HELP qr_render_seconds Time spent rendering images, by code type.",
            "# TYPE qr_render_seconds summary",
        ]
        for kind, (count, total) in renders:
            lines.append(f'qr_render_seconds_count{{type="{kind}"}} {count}')
            lines.append(f'qr_render_seconds_sum{{type="{kind}"}} {total:.6f}')
        return "\n".join(lines) + "\n"
