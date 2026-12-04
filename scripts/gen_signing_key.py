"""Create an Ed25519 signing key and an API key for POST /sign.

    python scripts/gen_signing_key.py secrets/signing_key.pem [caller-label]

Writes the private key and a new API key (both mode 0600, never overwritten) and the
public key next to it, then prints the key id and the SHA-256 of the API key to put in
SIGNING_CALLERS entry ``label:scrypt$salt$hash`` (label defaults to "default"; add tokens for
further callers with scripts/gen_api_key.py). The token is not printed, so it never lands in terminal
scrollback or CI logs; hand the .apikey file's content to the systems that sign, then
delete the file. Keep all of these out of git.
"""

import os
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from signing import caller_entry, key_id  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gen_api_key import write_token  # noqa: E402


def main() -> int:
    """Generate the key pair and API key described in the module docstring."""
    if len(sys.argv) not in (2, 3):
        print(__doc__, file=sys.stderr)
        return 2
    private_path = Path(sys.argv[1])
    label = sys.argv[2] if len(sys.argv) == 3 else "default"
    try:
        caller_entry(label, "")  # check the label before any file is written
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2
    public_path = private_path.with_suffix(".pub.pem")
    api_key_path = private_path.with_suffix(".apikey")
    if private_path.exists() or public_path.exists() or api_key_path.exists():
        print(f"Refusing to overwrite files next to {private_path}", file=sys.stderr)
        return 1
    private_path.parent.mkdir(parents=True, exist_ok=True)

    key = Ed25519PrivateKey.generate()
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    fd = os.open(private_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(pem)
    public_path.write_bytes(
        key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
    )

    entry = write_token(api_key_path, label)
    print(f"Private key : {private_path} (mode 0600)")
    print(f"Public key  : {public_path}")
    print(f"API key     : {api_key_path} (mode 0600) <- give it to the systems that sign")
    print(f"Key id (kid): {key_id(key.public_key())}")
    print(f"SIGNING_CALLERS={entry}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
