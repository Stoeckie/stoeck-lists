"""Verification of Alexa requests, as Amazon requires for skills hosted outside AWS Lambda.

https://developer.amazon.com/en-US/docs/alexa/custom-skills/host-a-custom-skill-as-a-web-service.html

1. SignatureCertChainUrl: https, host s3.amazonaws.com, port 443 (if given), path (normalized) starting /echo.api/.
2. The chain at that URL (downloaded once, cached in memory and on disk): valid at the current time, chaining to a
   trusted root, the signing certificate's subject alternative names include echo-api.amazon.com.
3. Signature-256: base64 RSA PKCS#1 v1.5 SHA-256 signature of the raw request body by that certificate.
4. request.timestamp within 150 seconds of now.
5. The application id of the request is the configured skill id.
Any failure raises VerificationError; the server answers 400 without saying why.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import logging
import os
import posixpath
import re
import ssl
import threading
import time
import urllib.parse
import urllib.request
import warnings

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.x509.verification import DNSName, PolicyBuilder, Store, VerificationError as ChainError

from . import files

log = logging.getLogger("stoeck_lists.verify")

ECHO_HOST = "echo-api.amazon.com"
MAX_SKEW = 150
MAX_CHAIN = 64 * 1024


class VerificationError(Exception):
    pass


def check_cert_url(url: str) -> str:
    """The normalized certificate chain URL; raises VerificationError unless it is one Amazon uses."""
    try:
        parts = urllib.parse.urlsplit(url or "")
        port = parts.port
    except ValueError:
        raise VerificationError("bad certificate URL") from None
    if parts.scheme.lower() != "https":
        raise VerificationError("certificate URL is not https")
    if (parts.hostname or "").lower() != "s3.amazonaws.com":
        raise VerificationError("certificate URL host")
    if port not in (None, 443):
        raise VerificationError("certificate URL port")
    if parts.username or parts.password:
        raise VerificationError("certificate URL user info")
    path = posixpath.normpath(urllib.parse.unquote(parts.path)) if parts.path else ""
    if not path.startswith("/echo.api/"):
        raise VerificationError("certificate URL path")
    return urllib.parse.urlunsplit(("https", "s3.amazonaws.com:443", path, parts.query, ""))


def default_roots() -> list[x509.Certificate]:
    paths = ssl.get_default_verify_paths()
    for candidate in (paths.cafile, "/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt"):
        if candidate and os.path.exists(candidate):
            return load_roots(candidate)
    raise VerificationError("no trusted root certificates found (set ca_file)")


def load_roots(path: str) -> list[x509.Certificate]:
    """The certificates of a PEM bundle; ones the library refuses (some old roots break RFC 5280) are left out."""
    with open(path, "rb") as f:
        data = f.read()
    out = []
    for block in re.findall(rb"-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----", data, re.S):
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                out.append(x509.load_pem_x509_certificate(block))
        except ValueError:
            continue
    if not out:
        raise VerificationError(f"no certificates in {path}")
    return out


def _fetch(url: str) -> bytes:
    context = ssl.create_default_context()
    request = urllib.request.Request(url, headers={"User-Agent": "stoeck-lists"})
    with urllib.request.urlopen(request, timeout=5, context=context) as r:
        data = r.read(MAX_CHAIN + 1)
    if len(data) > MAX_CHAIN:
        raise VerificationError("certificate chain too large")
    return data


class RequestVerifier:
    def __init__(self, skill_id: str, roots: list[x509.Certificate] | None = None, cache_dir: str | None = None,
                 fetch=_fetch, now=time.time, max_skew: int = MAX_SKEW):
        if not skill_id:
            raise ValueError("a skill id is needed")
        self.skill_id = skill_id
        self.roots = roots if roots is not None else default_roots()
        self.store = Store(self.roots)
        self.cache_dir = cache_dir
        self.fetch = fetch
        self.now = now
        self.max_skew = max_skew
        self._chains: dict[str, list[x509.Certificate]] = {}
        self._lock = threading.Lock()

    def _chain(self, url: str) -> list[x509.Certificate]:
        with self._lock:
            chain = self._chains.get(url)
            if chain is not None:
                return chain
            name = hashlib.sha256(url.encode()).hexdigest() + ".pem"
            path = os.path.join(self.cache_dir, name) if self.cache_dir else None
            data = None
            if path and os.path.exists(path):
                with open(path, "rb") as f:
                    data = f.read()
            if data is None:
                try:
                    data = self.fetch(url)
                except VerificationError:
                    raise
                except Exception as e:  # noqa: BLE001
                    raise VerificationError(f"cannot download the certificate chain: {type(e).__name__}") from None
            try:
                chain = x509.load_pem_x509_certificates(data)
            except ValueError:
                raise VerificationError("certificate chain is not PEM") from None
            if path:
                try:
                    os.makedirs(self.cache_dir, mode=0o700, exist_ok=True)
                    files.write_private(path, data)
                except OSError:
                    log.warning("cannot cache the certificate chain in %s", self.cache_dir)
            if len(self._chains) > 20:
                self._chains.clear()
            self._chains[url] = chain
            return chain

    def check_chain(self, chain: list[x509.Certificate]) -> x509.Certificate:
        """The signing certificate, if [chain] is valid now, trusted, and for echo-api.amazon.com."""
        if not chain:
            raise VerificationError("empty certificate chain")
        leaf, intermediates = chain[0], chain[1:]
        moment = dt.datetime.fromtimestamp(self.now(), dt.timezone.utc)
        if not (leaf.not_valid_before_utc <= moment <= leaf.not_valid_after_utc):
            raise VerificationError("signing certificate expired or not yet valid")
        try:
            san = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        except x509.ExtensionNotFound:
            raise VerificationError("signing certificate without subject alternative names") from None
        if ECHO_HOST not in [n.lower() for n in san.get_values_for_type(x509.DNSName)]:
            raise VerificationError("signing certificate is not for " + ECHO_HOST)
        verifier = PolicyBuilder().store(self.store).time(moment).build_server_verifier(DNSName(ECHO_HOST))
        try:
            verifier.verify(leaf, intermediates)
        except ChainError:
            raise VerificationError("certificate chain not trusted") from None
        if not isinstance(leaf.public_key(), rsa.RSAPublicKey):
            raise VerificationError("signing key is not RSA")
        return leaf

    def verify(self, headers, body: bytes) -> dict:
        """The parsed request if it is a genuine Alexa request for this skill; else VerificationError."""
        url = check_cert_url(headers.get("SignatureCertChainUrl") or "")
        signature = headers.get("Signature-256") or ""
        if not signature:
            raise VerificationError("no Signature-256")
        try:
            sig = base64.b64decode(signature, validate=True)
        except ValueError:
            raise VerificationError("signature is not base64") from None
        leaf = self.check_chain(self._chain(url))
        try:
            leaf.public_key().verify(sig, body, padding.PKCS1v15(), hashes.SHA256())
        except InvalidSignature:
            raise VerificationError("bad signature") from None
        try:
            envelope = json.loads(body)
        except (ValueError, UnicodeDecodeError):
            raise VerificationError("body is not JSON") from None
        if not isinstance(envelope, dict):
            raise VerificationError("body is not a JSON object")
        stamp = (envelope.get("request") or {}).get("timestamp")
        try:
            when = dt.datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
            if when.tzinfo is None:
                raise ValueError
        except ValueError:
            raise VerificationError("bad timestamp") from None
        if abs(self.now() - when.timestamp()) > self.max_skew:
            raise VerificationError("timestamp too old")
        ids = application_ids(envelope)
        if not ids or any(i != self.skill_id for i in ids):
            raise VerificationError("wrong application id")
        return envelope


def application_ids(envelope: dict) -> list:
    """The application ids the request names (context and session): all of them must be this skill's."""
    system = (envelope.get("context") or {}).get("System") or {}
    ids = [(system.get("application") or {}).get("applicationId"),
           ((envelope.get("session") or {}).get("application") or {}).get("applicationId")]
    return [i for i in ids if i is not None]
