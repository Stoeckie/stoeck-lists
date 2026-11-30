"""A test PKI like Amazon's: root CA -> intermediate CA -> signing certificate for echo-api.amazon.com."""

from __future__ import annotations

import base64
import datetime as dt
from functools import lru_cache

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

NOW = dt.datetime(2026, 11, 29, 12, 0, tzinfo=dt.timezone.utc)


@lru_cache(maxsize=None)
def _key(n: int) -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _name(cn: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Test PKI"),
                      x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def _ca(subject: str, key, issuer: str, issuer_key, start, end, path_len: int | None) -> x509.Certificate:
    b = (x509.CertificateBuilder().subject_name(_name(subject)).issuer_name(_name(issuer))
         .public_key(key.public_key()).serial_number(x509.random_serial_number())
         .not_valid_before(start).not_valid_after(end)
         .add_extension(x509.BasicConstraints(ca=True, path_length=path_len), critical=True)
         .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=False,
                                      data_encipherment=False, key_agreement=False, key_cert_sign=True,
                                      crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
         .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False))
    if issuer_key is not key:
        b = b.add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(issuer_key.public_key()),
                            critical=False)
    return b.sign(issuer_key, hashes.SHA256())


class PKI:
    def __init__(self):
        self.root_key, self.inter_key, self.leaf_key = _key(1), _key(2), _key(3)
        start, end = NOW - dt.timedelta(days=3650), NOW + dt.timedelta(days=3650)
        self.root = _ca("Test Root CA", self.root_key, "Test Root CA", self.root_key, start, end, None)
        self.inter = _ca("Test Intermediate CA", self.inter_key, "Test Root CA", self.root_key, start, end, 0)

    def leaf(self, names=("echo-api.amazon.com",), start=None, end=None, key=None, issuer=None) -> x509.Certificate:
        key = key or self.leaf_key
        issuer_cert, issuer_key = issuer or (self.inter, self.inter_key)
        b = (x509.CertificateBuilder().subject_name(_name(names[0] if names else "no-san"))
             .issuer_name(issuer_cert.subject).public_key(key.public_key())
             .serial_number(x509.random_serial_number())
             .not_valid_before(start or NOW - dt.timedelta(days=30))
             .not_valid_after(end or NOW + dt.timedelta(days=300))
             .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
             .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=True,
                                          data_encipherment=False, key_agreement=False, key_cert_sign=False,
                                          crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
             .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH,
                                                   ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False)
             .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
             .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(issuer_key.public_key()),
                            critical=False))
        if names:
            b = b.add_extension(x509.SubjectAlternativeName([x509.DNSName(n) for n in names]), critical=False)
        return b.sign(issuer_key, hashes.SHA256())

    def chain_pem(self, leaf=None, with_intermediate=True) -> bytes:
        certs = [leaf or self.leaf()] + ([self.inter] if with_intermediate else [])
        return b"".join(c.public_bytes(serialization.Encoding.PEM) for c in certs)


def sign(body: bytes, key=None) -> str:
    key = key or _key(3)
    return base64.b64encode(key.sign(body, padding.PKCS1v15(), hashes.SHA256())).decode()


def other_key():
    return _key(4)
