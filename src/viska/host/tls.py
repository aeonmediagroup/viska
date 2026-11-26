"""The self-signed certificate of the local-network listener (docs/HOST_PROTOCOL.md). Qt-free.

``ensure`` creates an ECDSA P-256 key and a self-signed certificate once; ``renew``
replaces both. Clients trust the host by its pin (``cert-sha256:<base64url>`` of the
DER certificate), never through a CA. ``cryptography`` is imported only inside the
functions that create certificates, so a client that only reads pins never needs it.
The private key is never logged.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import hashlib
import logging
import os
import ssl
import sys
from pathlib import Path

log = logging.getLogger("viska.host")

PIN_PREFIX = "cert-sha256:"
PIN_DIGEST_CHARS = 43  # base64url of 32 bytes, without padding
CERT_NAME = "host.crt"
KEY_NAME = "host.key"
CERT_DNS_NAME = "viska-host.invalid"
CERT_COMMON_NAME = "Viska host"


def tls_directory() -> Path:
    """``host-tls`` inside the app data directory (next to history and models)."""
    import platformdirs

    return Path(platformdirs.user_data_dir("viska")) / "host-tls"


def pin_of(cert_der: bytes) -> str:
    """The pin of a DER-encoded certificate: ``cert-sha256:`` plus 43 base64url characters."""
    digest = hashlib.sha256(cert_der).digest()
    return PIN_PREFIX + base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def parse_pin(text: object) -> bytes | None:
    """The 32 digest bytes of a valid pin, else None (exact prefix, 43 base64url characters)."""
    if not isinstance(text, str) or not text.startswith(PIN_PREFIX):
        return None
    body = text[len(PIN_PREFIX):]
    if len(body) != PIN_DIGEST_CHARS or not body.isascii():
        return None
    try:
        raw = base64.b64decode(body.replace("-", "+").replace("_", "/") + "=", validate=True)
    except (binascii.Error, ValueError):
        return None
    if len(raw) != 32:
        return None
    # Reject non-canonical encodings (spare bits set in the last character).
    if base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii") != body:
        return None
    return raw


def cert_pin(cert_path: Path) -> str | None:
    """The pin of the PEM certificate stored at ``cert_path``, or None when unreadable."""
    try:
        der = ssl.PEM_cert_to_DER_cert(cert_path.read_text("ascii"))
    except (OSError, ValueError):
        return None
    return pin_of(der)


def _paths(directory: Path) -> tuple[Path, Path]:
    return directory / CERT_NAME, directory / KEY_NAME


def _generate() -> tuple[bytes, bytes]:
    """(key PEM, certificate PEM) for a new host identity."""
    import datetime

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, CERT_COMMON_NAME)])
    # RFC 5280 "no well-defined expiration" is 9999-12-31 23:59:59Z.
    never = datetime.datetime(9999, 12, 31, 23, 59, 59)
    now = datetime.datetime.now(datetime.UTC).replace(microsecond=0)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(never)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True, content_commitment=False, key_encipherment=False,
                data_encipherment=False, key_agreement=False, key_cert_sign=False,
                crl_sign=False, encipher_only=False, decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName(CERT_DNS_NAME)]), critical=False
        )
        .sign(key, hashes.SHA256())
    )
    key_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    return key_pem, certificate.public_bytes(serialization.Encoding.PEM)


def _write_exclusive(path: Path, data: bytes, mode: int) -> None:
    """Create ``path`` (it must not exist) with ``mode``; never overwrites."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    fd = os.open(path, flags, mode)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
    except BaseException:
        with contextlib.suppress(OSError):
            path.unlink()
        raise


def _make_directory(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    if sys.platform != "win32":
        directory.chmod(0o700)


def ensure(directory: Path | None = None) -> tuple[Path, Path]:
    """(certificate path, key path); creates both only when one is missing.

    Raises ``ImportError`` without ``cryptography`` and ``OSError`` when the
    directory cannot be written.
    """
    directory = directory or tls_directory()
    cert_path, key_path = _paths(directory)
    if cert_path.is_file() and key_path.is_file():
        return cert_path, key_path
    _make_directory(directory)
    # A half pair (one file lost) is replaced as a whole: the old file is useless alone.
    for stale in (cert_path, key_path):
        with contextlib.suppress(FileNotFoundError):
            stale.unlink()
    key_pem, cert_pem = _generate()
    _write_exclusive(key_path, key_pem, 0o600)
    try:
        _write_exclusive(cert_path, cert_pem, 0o644)
    except BaseException:
        with contextlib.suppress(OSError):
            key_path.unlink()
        raise
    log.info("host_certificate_created")
    return cert_path, key_path


def renew(directory: Path | None = None) -> tuple[Path, Path]:
    """New key and certificate, replacing the old pair atomically.

    Every local-network pairing made with the old certificate stops working.
    """
    directory = directory or tls_directory()
    cert_path, key_path = _paths(directory)
    _make_directory(directory)
    key_pem, cert_pem = _generate()
    key_tmp = key_path.with_name(KEY_NAME + ".new")
    cert_tmp = cert_path.with_name(CERT_NAME + ".new")
    for leftover in (key_tmp, cert_tmp):
        with contextlib.suppress(FileNotFoundError):
            leftover.unlink()
    try:
        _write_exclusive(key_tmp, key_pem, 0o600)
        _write_exclusive(cert_tmp, cert_pem, 0o644)
        os.replace(key_tmp, key_path)
        os.replace(cert_tmp, cert_path)
    finally:
        for leftover in (key_tmp, cert_tmp):
            with contextlib.suppress(OSError):
                leftover.unlink()
    log.info("host_certificate_renewed")
    return cert_path, key_path
