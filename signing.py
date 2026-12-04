"""
Ed25519 signatures for anti-counterfeit codes.

A signed code is an https URL whose last two query parameters are
``kid=<key id>&sig=<signature>``:

    https://id.gs1.org/01/09506000134352/10/ABC123?17=271231&kid=Ab12Cd34Ef5&sig=<86 chars>

The signature covers the exact URL text before ``[?&]kid=``, prefixed with a version tag,
so verification never depends on URL normalisation. A signature proves the code was issued
by the key holder (no one can invent a new batch or change a date); it does not stop
someone from photocopying a genuine code.
"""

import base64
import hashlib
import hmac
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, FrozenSet, Iterable, List, Optional
from urllib.parse import urlsplit

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from codes import CodeError

DOMAIN_TAG = b"qrbarcode-sig-v1\n"
MAX_URL_LENGTH = 1000
# Fixed-length tail "?kid=<11>&sig=<86>" (or "&kid=..."): matched on the last 107 characters
# only, so verification stays linear in the URL length (no backtracking over the base URL)
SIGNATURE_TAIL = re.compile(r"[?&]kid=(?P<kid>[A-Za-z0-9_-]{11})&sig=(?P<sig>[A-Za-z0-9_-]{86})")
TAIL_LENGTH = 1 + len("kid=") + 11 + len("&sig=") + 86


def b64url(data: bytes) -> str:
    """Unpadded base64url."""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64url(text: str) -> bytes:
    """Decode unpadded base64url."""
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def raw_public_key(key: Ed25519PublicKey) -> bytes:
    """The 32-byte public key."""
    return key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def key_id(key: Ed25519PublicKey) -> str:
    """Key id: base64url of the first 8 bytes of SHA-256(public key) (11 characters)."""
    return b64url(hashlib.sha256(raw_public_key(key)).digest()[:8])


def parse_hosts(text: str) -> FrozenSet[str]:
    """Comma-separated host names (SIGNING_ALLOWED_HOSTS), lower-cased."""
    return frozenset(h.strip().lower() for h in text.split(",") if h.strip())


def url_host(url: str) -> str:
    """Lower-cased host of a URL ("" when it has none or cannot be parsed)."""
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def message(base: str, kid: str) -> bytes:
    """Bytes that are signed: version tag, key id, then the exact unsigned URL."""
    return DOMAIN_TAG + kid.encode() + b"\n" + base.encode()


@dataclass(frozen=True)
class Verification:
    """Result of verifying a scanned URL."""

    valid: bool
    reason: str
    kid: Optional[str] = None
    url: Optional[str] = None  # the URL without kid/sig


class KeyRing:
    """One signing key (optional) plus the public keys that verification accepts."""

    def __init__(
        self,
        signing_key: Optional[Ed25519PrivateKey] = None,
        public_keys: Iterable[Ed25519PublicKey] = (),
        allowed_hosts: Iterable[str] = (),
    ):
        """
        Index public keys by kid; the signing key's public key is always included.

        `allowed_hosts` (exact, case-insensitive host names) limits which URLs are signed and
        accepted as valid, so a leaked API key cannot vouch for a look-alike phishing domain.
        Empty means any https host.
        """
        self.signing_key = signing_key
        self.allowed_hosts = frozenset(h.lower() for h in allowed_hosts)
        keys: List[Ed25519PublicKey] = list(public_keys)
        if signing_key is not None:
            keys.insert(0, signing_key.public_key())
        self.public_keys: Dict[str, Ed25519PublicKey] = {key_id(k): k for k in keys}

    @classmethod
    def from_files(
        cls, private_key_file: str = "", public_key_files: str = "", allowed_hosts: str = ""
    ) -> "KeyRing":
        """Load a PEM private key and comma-separated PEM public keys (retired keys)."""
        signing_key = None
        if private_key_file:
            loaded = serialization.load_pem_private_key(
                Path(private_key_file).read_bytes(), password=None
            )
            if not isinstance(loaded, Ed25519PrivateKey):
                raise ValueError("SIGNING_KEY_FILE must contain an Ed25519 private key")
            signing_key = loaded
        public_keys = []
        for path in filter(None, (p.strip() for p in public_key_files.split(","))):
            public = serialization.load_pem_public_key(Path(path).read_bytes())
            if not isinstance(public, Ed25519PublicKey):
                raise ValueError(f"{path} is not an Ed25519 public key")
            public_keys.append(public)
        return cls(signing_key, public_keys, parse_hosts(allowed_hosts))

    @classmethod
    def from_jwks(cls, jwks: dict, allowed_hosts: str = "") -> "KeyRing":
        """Verify-only ring from a JWKS document (e.g. /.well-known/qr-signing-keys.json)."""
        keys = []
        for jwk in jwks.get("keys", []):
            if jwk.get("kty") == "OKP" and jwk.get("crv") == "Ed25519":
                key = Ed25519PublicKey.from_public_bytes(unb64url(jwk["x"]))
                if "kid" in jwk and jwk["kid"] != key_id(key):
                    raise ValueError(f"JWKS kid {jwk['kid']} does not match its key")
                keys.append(key)
        return cls(public_keys=keys, allowed_hosts=parse_hosts(allowed_hosts))

    def host_allowed(self, url: str) -> bool:
        """Whether `url`'s host may be signed / accepted (always true without an allowlist)."""
        return not self.allowed_hosts or url_host(url) in self.allowed_hosts

    @property
    def can_sign(self) -> bool:
        """Whether a private key is configured."""
        return self.signing_key is not None

    @property
    def signing_kid(self) -> Optional[str]:
        """Key id of the signing key, if any."""
        return key_id(self.signing_key.public_key()) if self.signing_key else None

    def sign(self, url: str) -> str:
        """Append kid and sig to an https URL. Raises CodeError for unsuitable URLs."""
        if self.signing_key is None:
            raise RuntimeError("No signing key configured")
        if not url.startswith("https://") or any(c.isspace() for c in url) or "#" in url:
            raise CodeError("Only https URLs without spaces or fragments can be signed")
        if re.search(r"[?&](kid|sig)=", url):
            raise CodeError("URL already contains kid or sig parameters")
        if not self.host_allowed(url):
            raise CodeError("This URL's host is not allowed for signing on this server")
        kid = key_id(self.signing_key.public_key())
        signature = self.signing_key.sign(message(url, kid))
        signed = f"{url}{'&' if '?' in url else '?'}kid={kid}&sig={b64url(signature)}"
        if len(signed) > MAX_URL_LENGTH:
            raise CodeError(f"Signed URL would exceed {MAX_URL_LENGTH} characters")
        return signed

    def verify(self, signed_url: str) -> Verification:
        """Check that kid/sig are the last parameters and the signature matches a known key."""
        candidate = signed_url.strip()
        base, tail = candidate[:-TAIL_LENGTH], candidate[-TAIL_LENGTH:]
        match = SIGNATURE_TAIL.fullmatch(tail)
        if (
            not match
            or len(candidate) > MAX_URL_LENGTH
            or not base.startswith("https://")
            or len(base) <= len("https://")
            or any(c.isspace() or c == "#" for c in base)
        ):
            return Verification(False, "not a signed URL (kid and sig must be the last parameters)")
        kid = match["kid"]
        public = self.public_keys.get(kid)
        if public is None:
            return Verification(False, "unknown key id", kid=kid, url=base)
        try:
            public.verify(unb64url(match["sig"]), message(base, kid))
        except (InvalidSignature, ValueError):
            return Verification(False, "signature does not match", kid=kid, url=base)
        if not self.host_allowed(base):
            return Verification(False, "host not allowed", kid=kid, url=base)
        return Verification(True, "ok", kid=kid, url=base)

    def jwks(self) -> dict:
        """Public keys as a JSON Web Key Set (OKP / Ed25519, RFC 8037)."""
        return {
            "keys": [
                {"kty": "OKP", "crv": "Ed25519", "x": b64url(raw_public_key(k)), "kid": kid}
                | {"use": "sig", "alg": "EdDSA"}
                for kid, k in self.public_keys.items()
            ]
        }


# Caller credentials: random bearer tokens, stored only as scrypt hashes. A token from
# scripts/gen_api_key.py is 256 random bits, but the server cannot tell how an entry's token
# was made, so it uses a memory-hard hash: a leaked SIGNING_CALLERS value cannot be
# brute-forced cheaply even for a weak hand-made token. ~16 MiB and a few tens of ms per check.
SCRYPT_N, SCRYPT_R, SCRYPT_P, SCRYPT_LEN = 2**14, 8, 1, 32
_LABEL = re.compile(r"[A-Za-z0-9_-]{1,32}")
_B64 = r"[A-Za-z0-9_-]+"
_ENTRY = re.compile(rf"(?P<label>[^:]*):scrypt\$(?P<salt>{_B64})\$(?P<hash>{_B64})")


@dataclass(frozen=True)
class Caller:
    """One system allowed to call /sign: its label (logged) and its token's scrypt hash."""

    label: str
    salt: bytes
    hashed: bytes


def scrypt_hash(token: str, salt: bytes) -> bytes:
    """scrypt(token, salt) with this module's parameters."""
    return hashlib.scrypt(
        token.encode(), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=SCRYPT_LEN
    )


def caller_entry(label: str, token: str) -> str:
    """The ``label:scrypt$salt$hash`` entry for SIGNING_CALLERS (fresh random salt)."""
    if not _LABEL.fullmatch(label):
        raise ValueError("Label must be 1-32 letters, digits, '-' or '_'")
    salt = os.urandom(16)
    return f"{label}:scrypt${b64url(salt)}${b64url(scrypt_hash(token, salt))}"


def parse_callers(text: str) -> List[Caller]:
    """
    Parse SIGNING_CALLERS (comma-separated ``label:scrypt$salt$hash``). Raises ValueError.

    Entries in the old SHA-256 format are refused instead of ignored, so a server that still
    has them fails at startup rather than rejecting every caller later.
    """
    callers = []
    for entry in filter(None, (e.strip() for e in text.split(","))):
        match = _ENTRY.fullmatch(entry)
        if not match or not _LABEL.fullmatch(match["label"]):
            raise ValueError(
                "SIGNING_CALLERS entries must be label:scrypt$salt$hash; create them with "
                "scripts/gen_api_key.py (old SHA-256 entries are no longer accepted)"
            )
        callers.append(Caller(match["label"], unb64url(match["salt"]), unb64url(match["hash"])))
    return callers


def find_caller(token: str, callers: Iterable[Caller]) -> Optional[str]:
    """Label of the caller whose token this is, or None. Checks every entry, in constant time."""
    found: Optional[str] = None
    for caller in callers:
        if hmac.compare_digest(scrypt_hash(token, caller.salt), caller.hashed) and found is None:
            found = caller.label
    return found
