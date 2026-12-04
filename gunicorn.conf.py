import os
import re

from gunicorn.glogging import Logger

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


def escape_controls(value: str) -> str:
    """Show control characters as \\xNN so a crafted path cannot forge extra log lines."""
    return _CONTROL_CHARS.sub(lambda m: f"\\x{ord(m.group()):02x}", value)


class SafeAccessLogger(Logger):
    """Access log with control characters escaped in every field (e.g. %0a in the path)."""

    def atoms(self, resp, req, environ, request_time):
        """Escape the string fields gunicorn puts into access_log_format."""
        atoms = super().atoms(resp, req, environ, request_time)
        return {k: escape_controls(v) if isinstance(v, str) else v for k, v in atoms.items()}


bind = f"0.0.0.0:{os.environ.get('PORT', '8080')}"
# One worker: rendering is CPU-bound and holds the GIL, and the container gets half a CPU,
# so a second process adds memory (and doubles the per-process rate limits) without adding
# throughput. Threads keep an idle or slow connection (e.g. a browser preconnect) from
# tying up the worker until the timeout.
workers = 1
worker_class = "gthread"
threads = 4
# Recycle the worker now and then so memory fragmented by large images is returned
max_requests = 500
max_requests_jitter = 50
timeout = 30
graceful_timeout = 30
keepalive = 5
accesslog = "-"
# %(U)s is the path without the query string, so encoded content stays out of access logs
access_log_format = '%(h)s %(t)s "%(m)s %(U)s %(H)s" %(s)s %(b)s %(L)ss'
logger_class = SafeAccessLogger
errorlog = "-"
loglevel = "info"
# The runtime control socket (gunicorn 26+) is not used; don't expose it
control_socket_disable = True
# Heartbeat files live in tmpfs so the container root filesystem can be read-only
worker_tmp_dir = "/dev/shm"  # nosec B108 - the container's own tmpfs
