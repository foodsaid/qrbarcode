"""Create an API key for one more system that calls POST /sign.

    python scripts/gen_api_key.py secrets/n8n.apikey n8n

Writes a new API key to the file (mode 0600, never overwritten) and prints the
``label:sha256`` entry to append, comma-separated, to SIGNING_API_KEY_HASHES. Each caller
gets its own key, so logs name the caller and one key can be revoked without the others.
The key itself is never printed; hand the file's content to that system, then delete it.
"""

import hashlib
import os
import re
import secrets
import sys
from pathlib import Path


def valid_label(label: str) -> bool:
    """Labels appear in logs and in the env var: keep them short and plain."""
    return re.fullmatch(r"[A-Za-z0-9_-]{1,32}", label) is not None


def write_api_key(path: Path) -> str:
    """Write a new 256-bit API key to `path` (0600, must not exist); return its SHA-256 hex."""
    # A random token, not a human password: a fast hash is the right choice
    api_key = secrets.token_urlsafe(32)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(api_key + "\n")
    return hashlib.sha256(api_key.encode()).hexdigest()


def main() -> int:
    """Generate the API key described in the module docstring."""
    if len(sys.argv) != 3 or not valid_label(sys.argv[2]):
        print(__doc__, file=sys.stderr)
        print("Label must be 1-32 letters, digits, '-' or '_'", file=sys.stderr)
        return 2
    path, label = Path(sys.argv[1]), sys.argv[2]
    if path.exists():
        print(f"Refusing to overwrite {path}", file=sys.stderr)
        return 1
    digest = write_api_key(path)
    print(f"API key : {path} (mode 0600) <- give it to {label}")
    print(f"Append to SIGNING_API_KEY_HASHES: {label}:{digest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
