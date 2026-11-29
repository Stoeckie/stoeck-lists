"""End to end: `stoeck-lists serve` as a process, against a local etebase test server, with signed requests.

    python tools/e2e_serve.py http://127.0.0.1:3735 test1 ~/pw

The requests are signed with a test PKI (tests/certs.py): its root is the configured ca_file and its chain is put in
the certificate cache, so nothing is downloaded. Creates a list of its own and deletes it at the end. Only a local
server is accepted.
"""

import hashlib
import http.client
import json
import os
import socket
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from cryptography.hazmat.primitives import serialization  # noqa: E402

from stoeck_lists import files, vtodo  # noqa: E402
from stoeck_lists.etesync import EtebaseStore  # noqa: E402
from stoeck_lists.verify import check_cert_url  # noqa: E402
from tests import certs  # noqa: E402

SKILL = "amzn1.ask.skill.e2e-test"
URL = "https://s3.amazonaws.com/echo.api/echo-api-cert-e2e.pem"
checks = 0


def check(cond, what):
    global checks
    checks += 1
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        raise SystemExit(1)


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def main():
    server, user, pw_file = sys.argv[1], sys.argv[2], os.path.expanduser(sys.argv[3])
    if not server.startswith(("http://127.0.0.1", "http://localhost")):
        raise SystemExit("only a local test server")
    store = EtebaseStore(server, user, files.read_private(pw_file).strip())
    name = "Boodschappen E2E " + hashlib.sha256(str(time.time()).encode()).hexdigest()[:4]
    col = store.create_collection(name).uid
    seed = []
    for title, done in (("Melk", False), ("Pindakaas", True), ("Hagelslag", True)):  # done ones: vocabulary only
        uid, content = vtodo.new_vtodo(title, certs.NOW)
        if done:
            content = vtodo.complete(content, certs.NOW)
        seed.append(store.new_item(col, {"name": uid, "mtime": 1}, content, vtodo.refold))
    store.commit(col, seed)
    pki = certs.PKI()
    # the test chain is valid around certs.NOW; requests are stamped with the real time, so the leaf must be too
    import datetime as dt
    now = dt.datetime.now(dt.timezone.utc)
    pki.inter = certs._ca("Test Intermediate CA", pki.inter_key, "Test Root CA", pki.root_key,
                          now - dt.timedelta(days=1), now + dt.timedelta(days=30), 0)
    pki.root = certs._ca("Test Root CA", pki.root_key, "Test Root CA", pki.root_key, now - dt.timedelta(days=1),
                         now + dt.timedelta(days=30), None)
    leaf = pki.leaf(start=now - dt.timedelta(hours=1), end=now + dt.timedelta(days=10))
    proc = None
    with tempfile.TemporaryDirectory() as data:
        try:
            port = free_port()
            with open(os.path.join(data, "root.pem"), "wb") as f:
                f.write(pki.root.public_bytes(serialization.Encoding.PEM))
            os.makedirs(os.path.join(data, "certs"), mode=0o700)
            cache = hashlib.sha256(check_cert_url(URL).encode()).hexdigest() + ".pem"
            files.write_private(os.path.join(data, "certs", cache), pki.chain_pem(leaf))
            with open(os.path.join(data, "config.json"), "w") as f:
                json.dump({"server": server, "username": user, "password_file": pw_file, "skill_id": SKILL,
                           "listen": f"127.0.0.1:{port}", "ca_file": os.path.join(data, "root.pem")}, f)
            env = dict(os.environ, PYTHONPATH=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            proc = subprocess.Popen([sys.executable, "-m", "stoeck_lists", "--data", data, "serve"], env=env,
                                    stderr=open(os.path.join(data, "serve.log"), "w"))
            for _ in range(100):  # until the start refresh wrote lists.json
                if os.path.exists(os.path.join(data, "lists.json")) and os.path.exists(
                        os.path.join(data, "vocabulary.json")):
                    break
                time.sleep(0.2)
            time.sleep(0.5)
            with open(os.path.join(data, "lists.json")) as f:
                lists = json.load(f)["lists"]
            entry = next(e for e in lists if e["uid"] == col)
            check(entry["name"] == name, f"refresh at start found the new list {name!r}")
            spoken = entry["synonyms"][0]

            def post(body: bytes, signature=None, cert_url=URL):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
                conn.request("POST", "/alexa/", body, {"Content-Type": "application/json",
                                                       "SignatureCertChainUrl": cert_url,
                                                       "Signature-256": signature or certs.sign(body)})
                r = conn.getresponse()
                return r.status, r.read()

            def ask(intent, item=None, lst=None, attrs=None, skill=SKILL, locale="en-GB"):
                slots = {}
                if item:
                    slots["Item"] = {"name": "Item", "value": item}
                if lst:
                    slots["List"] = {"name": "List", "value": lst}
                body = json.dumps({
                    "version": "1.0",
                    "session": {"new": attrs is None, "sessionId": "s", "attributes": attrs or {},
                                "application": {"applicationId": skill}, "user": {"userId": "amzn1.ask.account.E"}},
                    "context": {"System": {"application": {"applicationId": skill},
                                           "user": {"userId": "amzn1.ask.account.E"}}},
                    "request": {"type": "IntentRequest", "requestId": "r", "locale": locale,
                                "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                "intent": {"name": intent, "slots": slots}}}).encode()
                return post(body)

            def say(*args, **kw):
                status, data_ = ask(*args, **kw)
                check(status == 200, f"{args} answered 200")
                return json.loads(data_)

            r = say("AddItem", "pinda casa", spoken)
            check(r["response"]["outputSpeech"]["text"] == f"Added Pindakaas to {name}.", "add pinda casa -> Pindakaas")
            r = say("AddItem", "milk", spoken)
            check(r["response"]["outputSpeech"]["text"] == f"Melk is already on {name}.", "milk: already there")
            r = say("AddItem", "hug a slack")
            check(r["response"]["outputSpeech"]["text"] == "Which list?", "no list: Which list?")
            r = say("ListOnly", lst=spoken, attrs=r["sessionAttributes"])
            check(r["response"]["outputSpeech"]["text"] == f"Added Hagelslag to {name}.", "answer adds Hagelslag")
            r = say("CheckItem", "milk", spoken)
            check(r["response"]["outputSpeech"]["text"] == f"Checked off Melk on {name}.", "check off milk")
            r = say("ReadList", lst=spoken)
            check(r["response"]["outputSpeech"]["text"] in (f"{name} has 2 items: Pindakaas and Hagelslag.",
                                                            f"{name} has 2 items: Hagelslag and Pindakaas."),
                  "read the list: " + r["response"]["outputSpeech"]["text"])
            # nl-NL: Dutch answers, Dutch matching
            r = say("AddItem", "pindakas", spoken, locale="nl-NL")
            check(r["response"]["outputSpeech"]["text"] == f"Pindakaas stond al op {name}.", "nl: pindakas al erop")
            r = say("AddItem", "een pak melk", spoken, locale="nl-NL")
            check(r["response"]["outputSpeech"]["text"] == f"Melk staat op {name}.", "nl: een pak melk -> Melk")
            r = say("ReadList", lst=spoken, locale="nl-NL")
            check(r["response"]["outputSpeech"]["text"].startswith(f"Op {name} staan 3 dingen: "),
                  "nl: lees de lijst voor: " + r["response"]["outputSpeech"]["text"])
            for locale in ("en-GB", "en-US", "nl-NL"):
                status, _ = ask("ReadList", lst=spoken, skill="amzn1.ask.skill.other", locale=locale)
                check(status == 400, f"other skill id ({locale}): 400")
            body = b'{"request": {}}'
            check(post(body, signature=certs.sign(b"x"))[0] == 400, "bad signature: 400")
            check(post(body, cert_url="https://evil.example/echo.api/x.pem")[0] == 400, "bad cert URL: 400")
            fresh = sorted((vtodo.view(i.content).title, vtodo.view(i.content).completed)
                           for i in EtebaseStore(server, user, files.read_private(pw_file).strip()).items(col)
                           if not i.deleted and i.content)
            check(fresh == [("Hagelslag", False), ("Hagelslag", True), ("Melk", False), ("Melk", True),
                            ("Pindakaas", False), ("Pindakaas", True)], f"the server has what the skill said: {fresh}")
            with open(os.path.join(data, "actions.jsonl")) as f:
                log_lines = [json.loads(x) for x in f]
            check(len(log_lines) == 8 and all("time" in x and "intent" in x for x in log_lines),
                  "8 actions logged (the question is not an action)")
            log_text = open(os.path.join(data, "actions.jsonl")).read() + open(os.path.join(data, "serve.log")).read()
            check(files.read_private(pw_file).strip() not in log_text and "amzn1.ask.account" not in log_text,
                  "no password or user id in the logs")
            check(os.stat(os.path.join(data, "actions.jsonl")).st_mode & 0o077 == 0, "action log mode 600")
        finally:
            if proc:
                proc.terminate()
                proc.wait(10)
            store.delete_collection(col)
    print(f"PASSED, {checks} checks")


if __name__ == "__main__":
    main()
