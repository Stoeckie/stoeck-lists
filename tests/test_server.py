"""The HTTP endpoint end to end: a real server on a free port, signed requests, the in-memory store."""

import datetime as dt
import http.client
import json
import os
import tempfile
import threading
import time
import unittest

from stoeck_lists import config, vtodo
from stoeck_lists.server import MAX_BODY, App, make_server
from stoeck_lists.skill import Skill
from stoeck_lists.tasks import TaskLists
from stoeck_lists.verify import RequestVerifier

from tests import certs
from tests.memstore import MemoryStore

SKILL = "amzn1.ask.skill.test-0000"
URL = "https://s3.amazonaws.com/echo.api/echo-api-cert-99.pem"


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pki = certs.PKI()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.settings = config.Settings(data_dir=self.tmp.name, skill_id=SKILL)
        self.store = MemoryStore()
        self.lidl = self.store.add_collection("Boodschappen Lidl")
        uid, content = vtodo.new_vtodo("Melk", certs.NOW)
        self.store.put(self.lidl, content)
        lists, _ = config.merge_lists([], self.store.collections())
        config.save_lists(self.settings.lists_file, lists)
        config.save_vocabulary(self.settings.vocabulary_file, [("Melk", 2), ("Hagelslag", 1)])
        self.now = time.time()
        verifier = RequestVerifier(SKILL, [self.pki.root], fetch=lambda url: self.pki.chain_pem(),
                                   now=lambda: certs.NOW.timestamp())
        skill = Skill(config.load_lists(self.settings.lists_file),
                      config.load_vocabulary(self.settings.vocabulary_file), TaskLists(lambda: self.store),
                      log_file=self.settings.log_file)
        self.app = App(self.settings, verifier, skill)
        self.server = make_server(self.app, "127.0.0.1", 0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def body(self, item="hagelslag", lst="lidl", skill=SKILL):
        return json.dumps({
            "version": "1.0",
            "session": {"new": True, "sessionId": "s", "application": {"applicationId": skill},
                        "user": {"userId": "u"}},
            "context": {"System": {"application": {"applicationId": skill}, "user": {"userId": "u"}}},
            "request": {"type": "IntentRequest", "requestId": "r", "locale": "en-GB",
                        "timestamp": certs.NOW.strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "intent": {"name": "AddItem", "slots": {"Item": {"name": "Item", "value": item},
                                                                "List": {"name": "List", "value": lst}}}},
        }).encode()

    def post(self, body, headers=None, path="/alexa/"):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Content-Type": "application/json", "SignatureCertChainUrl": URL,
             "Signature-256": certs.sign(body)}
        h.update(headers or {})
        conn.request("POST", path, body, {k: v for k, v in h.items() if v is not None})
        r = conn.getresponse()
        data = r.read()
        conn.close()
        return r.status, data

    def test_signed_request_is_answered(self):
        status, data = self.post(self.body())
        self.assertEqual(status, 200)
        answer = json.loads(data)
        self.assertEqual(answer["response"]["outputSpeech"]["text"], "Added Hagelslag to Boodschappen Lidl.")
        for path in ("/", "/alexa"):
            status, _ = self.post(self.body(item="melk"), path=path)
            self.assertEqual(status, 200)

    def test_rejections_say_nothing(self):
        body = self.body()
        with self.assertLogs("stoeck_lists.server", "WARNING"):
            for headers, b in [({"Signature-256": certs.sign(b"other")}, body),
                               ({"SignatureCertChainUrl": "https://evil.example/echo.api/c.pem"}, body),
                               ({"Signature-256": None}, body)]:
                status, data = self.post(b, headers)
                self.assertEqual((status, data), (400, b"bad request\n"))
            wrong_app = self.body(skill="amzn1.ask.skill.other")
            self.assertEqual(self.post(wrong_app)[0], 400)
        self.assertEqual(len(self.store.live(self.lidl)), 1)  # nothing added

    def test_body_limit(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.putrequest("POST", "/alexa/")
        conn.putheader("Content-Length", str(MAX_BODY + 1))
        conn.endheaders()
        r = conn.getresponse()
        self.assertEqual(r.status, 413)
        conn.close()

    def test_other_paths_and_health(self):
        self.assertEqual(self.post(self.body(), path="/other")[0], 404)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/healthz")
        r = conn.getresponse()
        self.assertEqual((r.status, r.read()), (200, b"ok\n"))
        self.assertEqual(r.getheader("Server"), "stoeck-lists")

    def test_lists_reloaded_when_the_file_changes(self):
        lists = config.load_lists(self.settings.lists_file)
        lists[0].synonyms.append("schwarz")
        time.sleep(0.01)
        config.save_lists(self.settings.lists_file, lists)
        os.utime(self.settings.lists_file, ns=(time.time_ns() + 10**9, time.time_ns() + 10**9))
        status, data = self.post(self.body(lst="schwarz"))
        self.assertEqual(json.loads(data)["response"]["outputSpeech"]["text"], "Added Hagelslag to Boodschappen Lidl.")


if __name__ == "__main__":
    unittest.main()
