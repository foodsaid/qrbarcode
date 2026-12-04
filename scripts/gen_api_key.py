"""Create a bearer token for one system that calls POST /sign.

    python scripts/gen_api_key.py secrets/<name>.apikey <name>

Writes a new random token to the file (mode 0600, never overwritten) and prints the
``label:scrypt$salt$hash`` entry to add, comma-separated, to SIGNING_CALLERS. Each caller
gets its own token, so logs name the caller and one token can be revoked alone. The token
itself is never printed; hand the file's content to that system, then delete the file.
"""

import os
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from signing import caller_entry  # noqa: E402


def write_token(path: Path, label: str) -> str:
    """Write a new 256-bit token to `path` (0600, must not exist); return its SIGNING_CALLERS entry."""
    token = secrets.token_urlsafe(32)
    entry = caller_entry(label, token)  # validates the label before anything is written
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(token + "\n")
    return entry


def main() -> int:
    """Generate the token described in the module docstring."""
    if len(sys.argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    path, label = Path(sys.argv[1]), sys.argv[2]
    if path.exists():
        print(f"Refusing to overwrite {path}", file=sys.stderr)
        return 1
    try:
        entry = write_token(path, label)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2
    print(f"Token   : {path} (mode 0600) <- give it to {label}")
    print(f"Add to SIGNING_CALLERS: {entry}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
