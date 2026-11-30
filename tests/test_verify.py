import datetime as dt
import json
import os
import tempfile
import unittest

from stoeck_lists.verify import RequestVerifier, VerificationError, check_cert_url

from tests import certs

SKILL = "amzn1.ask.skill.test-0000"
URL = "https://s3.amazonaws.com/echo.api/echo-api-cert-99.pem"


def envelope(skill=SKILL, when=None, session_skill=None, locale="en-GB"):
    stamp = (when or certs.NOW).strftime("%Y-%m-%dT%H:%M:%SZ")
    env = {"version": "1.0",
           "session": {"new": True, "sessionId": "s", "application": {"applicationId": session_skill or skill},
                       "user": {"userId": "amzn1.ask.account.TEST"}},
           "context": {"System": {"application": {"applicationId": skill},
                                  "user": {"userId": "amzn1.ask.account.TEST"}}},
           "request": {"type": "LaunchRequest", "requestId": "r", "timestamp": stamp, "locale": locale}}
    return json.dumps(env).encode()


class CertUrlTest(unittest.TestCase):
    def test_amazon_examples(self):
        for good in ("https://s3.amazonaws.com/echo.api/echo-api-cert.pem",
                     "https://s3.amazonaws.com:443/echo.api/echo-api-cert.pem",
                     "https://s3.amazonaws.com/echo.api/../echo.api/echo-api-cert.pem",
                     "HTTPS://S3.AMAZONAWS.COM/echo.api/echo-api-cert.pem"):
            self.assertTrue(check_cert_url(good).startswith("https://s3.amazonaws.com:443/echo.api/"), good)
        for bad in ("http://s3.amazonaws.com/echo.api/echo-api-cert.pem",
                    "https://notamazon.com/echo.api/echo-api-cert.pem",
                    "https://s3.amazonaws.com/EcHo.aPi/echo-api-cert.pem",
                    "https://s3.amazonaws.com/invalid.path/echo-api-cert.pem",
                    "https://s3.amazonaws.com:563/echo.api/echo-api-cert.pem",
                    "https://s3.amazonaws.com/echo.api/../evil/cert.pem",
                    "https://s3.amazonaws.com/echo.api/%2e%2e/evil/cert.pem",
                    "https://user@s3.amazonaws.com/echo.api/cert.pem",
                    "https://s3.amazonaws.com.evil.com/echo.api/cert.pem",
                    "", "s3.amazonaws.com/echo.api/cert.pem"):
            with self.assertRaises(VerificationError, msg=bad):
                check_cert_url(bad)


class VerifierTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pki = certs.PKI()

    def verifier(self, chain_pem=None, now=None, cache_dir=None, roots=None):
        self.fetched = []

        def fetch(url):
            self.fetched.append(url)
            return chain_pem if chain_pem is not None else self.pki.chain_pem()
        moment = (now or certs.NOW).timestamp()
        return RequestVerifier(SKILL, roots if roots is not None else [self.pki.root], cache_dir=cache_dir,
                               fetch=fetch, now=lambda: moment)

    def headers(self, body, key=None, url=URL):
        return {"SignatureCertChainUrl": url, "Signature-256": certs.sign(body, key)}

    def test_valid(self):
        body = envelope()
        env = self.verifier().verify(self.headers(body), body)
        self.assertEqual(env["request"]["type"], "LaunchRequest")

    def test_tampered_body(self):
        body = envelope()
        headers = self.headers(body)
        tampered = body.replace(b"LaunchRequest", b"IntentRequest")
        with self.assertRaisesRegex(VerificationError, "bad signature"):
            self.verifier().verify(headers, tampered)

    def test_signed_by_other_key(self):
        body = envelope()
        with self.assertRaisesRegex(VerificationError, "bad signature"):
            self.verifier().verify(self.headers(body, certs.other_key()), body)

    def test_missing_or_garbage_signature(self):
        body = envelope()
        with self.assertRaises(VerificationError):
            self.verifier().verify({"SignatureCertChainUrl": URL}, body)
        with self.assertRaises(VerificationError):
            self.verifier().verify({"SignatureCertChainUrl": URL, "Signature-256": "not base64!"}, body)

    def test_expired_certificate(self):
        leaf = self.pki.leaf(start=certs.NOW - dt.timedelta(days=400), end=certs.NOW - dt.timedelta(days=1))
        body = envelope()
        with self.assertRaisesRegex(VerificationError, "expired"):
            self.verifier(self.pki.chain_pem(leaf)).verify(self.headers(body), body)

    def test_not_yet_valid_certificate(self):
        leaf = self.pki.leaf(start=certs.NOW + dt.timedelta(days=1), end=certs.NOW + dt.timedelta(days=100))
        body = envelope()
        with self.assertRaises(VerificationError):
            self.verifier(self.pki.chain_pem(leaf)).verify(self.headers(body), body)

    def test_wrong_host_in_san(self):
        leaf = self.pki.leaf(names=("echo-api.amazon.com.evil.example", "www.example.com"))
        body = envelope()
        with self.assertRaisesRegex(VerificationError, "not for echo-api"):
            self.verifier(self.pki.chain_pem(leaf)).verify(self.headers(body), body)

    def test_no_san(self):
        leaf = self.pki.leaf(names=())
        body = envelope()
        with self.assertRaises(VerificationError):
            self.verifier(self.pki.chain_pem(leaf)).verify(self.headers(body), body)

    def test_wrong_cert_url_host(self):
        body = envelope()
        v = self.verifier()
        with self.assertRaisesRegex(VerificationError, "host"):
            v.verify(self.headers(body, url="https://evil.example/echo.api/cert.pem"), body)
        self.assertEqual(self.fetched, [])  # nothing downloaded from there

    def test_untrusted_root(self):
        """A self-made chain for echo-api.amazon.com that does not lead to a trusted root."""
        other = certs.PKI.__new__(certs.PKI)
        other.root_key, other.inter_key, other.leaf_key = certs._key(5), certs._key(6), certs._key(3)
        start, end = certs.NOW - dt.timedelta(days=10), certs.NOW + dt.timedelta(days=10)
        other.root = certs._ca("Evil Root", other.root_key, "Evil Root", other.root_key, start, end, None)
        other.inter = certs._ca("Evil Inter", other.inter_key, "Evil Root", other.root_key, start, end, 0)
        body = envelope()
        with self.assertRaisesRegex(VerificationError, "not trusted"):
            self.verifier(other.chain_pem(other.leaf())).verify(self.headers(body), body)

    def test_missing_intermediate(self):
        body = envelope()
        with self.assertRaisesRegex(VerificationError, "not trusted"):
            self.verifier(self.pki.chain_pem(with_intermediate=False)).verify(self.headers(body), body)

    def test_old_timestamp(self):
        body = envelope(when=certs.NOW - dt.timedelta(seconds=151))
        with self.assertRaisesRegex(VerificationError, "timestamp"):
            self.verifier().verify(self.headers(body), body)
        body = envelope(when=certs.NOW - dt.timedelta(seconds=149))
        self.verifier().verify(self.headers(body), body)

    def test_future_timestamp(self):
        body = envelope(when=certs.NOW + dt.timedelta(seconds=200))
        with self.assertRaisesRegex(VerificationError, "timestamp"):
            self.verifier().verify(self.headers(body), body)

    def test_application_id_is_checked_alike_for_every_locale(self):
        # one skill, three locales: the same skill id, and no locale gets a looser check
        for locale in ("en-GB", "en-US", "nl-NL"):
            body = envelope(locale=locale)
            env = self.verifier().verify(self.headers(body), body)
            self.assertEqual(env["request"]["locale"], locale)
            for bad in (envelope(skill="amzn1.ask.skill.other", locale=locale),
                        envelope(session_skill="amzn1.ask.skill.other", locale=locale)):
                with self.assertRaisesRegex(VerificationError, "application id", msg=locale):
                    self.verifier().verify(self.headers(bad), bad)

    def test_wrong_application_id(self):
        body = envelope(skill="amzn1.ask.skill.someone-else")
        with self.assertRaisesRegex(VerificationError, "application id"):
            self.verifier().verify(self.headers(body), body)
        body = envelope(session_skill="amzn1.ask.skill.someone-else")
        with self.assertRaisesRegex(VerificationError, "application id"):
            self.verifier().verify(self.headers(body), body)

    def test_not_pem(self):
        body = envelope()
        with self.assertRaises(VerificationError):
            self.verifier(b"<html>hello</html>").verify(self.headers(body), body)

    def test_chain_cached_in_memory_and_on_disk(self):
        with tempfile.TemporaryDirectory() as d:
            cache = os.path.join(d, "certs")
            v = self.verifier(cache_dir=cache)
            body = envelope()
            v.verify(self.headers(body), body)
            v.verify(self.headers(body), body)
            self.assertEqual(len(self.fetched), 1)
            self.assertEqual(len(os.listdir(cache)), 1)
            v2 = self.verifier(cache_dir=cache)
            v2.verify(self.headers(body), body)
            self.assertEqual(self.fetched, [])  # read from disk
            # the cached chain is checked again each time: expired later means rejected
            later = self.verifier(cache_dir=cache, now=certs.NOW + dt.timedelta(days=400))
            body = envelope(when=certs.NOW + dt.timedelta(days=400))
            with self.assertRaises(VerificationError):
                later.verify(self.headers(body), body)


class RealAmazonChainTest(unittest.TestCase):
    """Amazon's own (expired since 2023-12-23) chain passes the same checks while it was valid."""

    def test_real_chain(self):
        from cryptography import x509
        from stoeck_lists.verify import default_roots
        try:
            roots = default_roots()
        except VerificationError:
            self.skipTest("no system root certificates")
        with open(os.path.join(os.path.dirname(__file__), "data", "echo-api-cert-12.pem"), "rb") as f:
            chain = x509.load_pem_x509_certificates(f.read())
        when = dt.datetime(2023, 6, 1, tzinfo=dt.timezone.utc).timestamp()
        leaf = RequestVerifier(SKILL, roots, now=lambda: when).check_chain(chain)
        self.assertIn("echo-api.amazon.com", leaf.subject.rfc4514_string())
        with self.assertRaisesRegex(VerificationError, "expired"):
            RequestVerifier(SKILL, roots, now=lambda: certs.NOW.timestamp()).check_chain(chain)


if __name__ == "__main__":
    unittest.main()
