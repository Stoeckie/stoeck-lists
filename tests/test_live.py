"""Against a real etebase server (skipped unless configured). Only ever a local test server:

    STOECK_LISTS_TEST_SERVER=http://127.0.0.1:3735 STOECK_LISTS_TEST_USER=test1 \\
    STOECK_LISTS_TEST_PASSWORD_FILE=~/pw python -m unittest tests.test_live

Creates a list of its own and deletes it at the end. Writes the VTODOs it made to $STOECK_LISTS_ICS_DIR (if set),
for the Tasks.org parser check (tools/jvm).
"""

import datetime as dt
import os
import secrets
import unittest

from stoeck_lists import config, files, ical, vtodo
from stoeck_lists.skill import Skill
from stoeck_lists.tasks import TaskLists

SERVER = os.environ.get("STOECK_LISTS_TEST_SERVER")
USER = os.environ.get("STOECK_LISTS_TEST_USER")
PASSWORD_FILE = os.path.expanduser(os.environ.get("STOECK_LISTS_TEST_PASSWORD_FILE", ""))
ICS_DIR = os.environ.get("STOECK_LISTS_ICS_DIR")

# as Tasks.org writes a task, with things this skill does not know
TASKS_ORG = (
    "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:+//IDN tasks.org//android-140300//EN\r\nBEGIN:VTODO\r\n"
    "DTSTAMP:20261120T101010Z\r\nUID:{uid}\r\nCREATED:20261120T101000Z\r\nLAST-MODIFIED:20261120T101010Z\r\n"
    "SUMMARY:Hagelslag\r\nDESCRIPTION:De pure\\, niet de melk\r\nPRIORITY:9\r\nSTATUS:NEEDS-ACTION\r\n"
    "X-APPLE-SORT-ORDER:3\r\nX-UNKNOWN-TO-US;P=\"a:b\":keep this\r\nCATEGORIES:ontbijt\r\nBEGIN:VALARM\r\n"
    "TRIGGER;RELATED=END:PT0S\r\nACTION:DISPLAY\r\nDESCRIPTION:Default\r\nEND:VALARM\r\nEND:VTODO\r\n"
    "END:VCALENDAR\r\n")


def login():
    if not SERVER.startswith(("http://127.0.0.1", "http://localhost")):
        raise RuntimeError("the live tests only run against a local test server")
    from stoeck_lists.etesync import EtebaseStore
    return EtebaseStore(SERVER, USER, files.read_private(PASSWORD_FILE).strip())


def intent(name, item=None, lst=None):
    slots = {}
    if item:
        slots["Item"] = {"name": "Item", "value": item}
    if lst:
        slots["List"] = {"name": "List", "value": lst}
    return {"version": "1.0", "session": {"new": True, "attributes": {}, "user": {"userId": "u"}},
            "context": {"System": {"user": {"userId": "u"}}},
            "request": {"type": "IntentRequest", "intent": {"name": name, "slots": slots}}}


@unittest.skipUnless(SERVER and USER and PASSWORD_FILE, "no test server configured")
class LiveTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.store = login()
        cls.name = "Boodschappen Live " + secrets.token_hex(3)
        cls.col = cls.store.create_collection(cls.name).uid

    @classmethod
    def tearDownClass(cls):
        cls.store.delete_collection(cls.col)

    def fresh(self):
        """The list as another client reads it (new login)."""
        out = {}
        for info in login().items(self.col):
            if not info.deleted and info.content:
                out[vtodo.view(info.content).title] = info
        return out

    def test_add_duplicate_complete(self):
        uid = "5517717718741617433"
        pending = self.store.new_item(self.col, {"name": uid, "mtime": 1}, TASKS_ORG.format(uid=uid).encode(),
                                      vtodo.refold)
        self.store.commit(self.col, [pending])
        lists, _ = config.merge_lists([], [c for c in login().collections() if c.uid == self.col])
        self.assertIn("boodschappen live " + self.name.split()[-1], lists[0].synonyms)
        spoken = lists[0].synonyms[0]
        task_lists = TaskLists(login)
        vocab = task_lists.vocabulary([self.col], 100) + [("Kaas", 1), ("Pindakaas", 1), ("Melk", 1)]
        skill = Skill(lists, vocab, task_lists)

        def say(*args):
            return skill.handle(intent(*args))["response"]["outputSpeech"]["text"]

        self.assertEqual(say("AddItem", "pinda casa", spoken), f"Added Pindakaas to {self.name}.")
        self.assertEqual(say("AddItem", "pinda kaas", spoken), f"Pindakaas is already on {self.name}.")
        self.assertEqual(say("AddItem", "hug a slack", spoken), f"Hagelslag is already on {self.name}.")
        self.assertIn("question mark", say("AddItem", "sellotape", spoken))
        self.assertEqual(say("CheckItem", "hug a slack", spoken), f"Checked off Hagelslag on {self.name}.")
        self.assertEqual(say("ReadList", None, spoken), f"{self.name} has 2 items: Pindakaas and Sellotape (?).")

        items = self.fresh()
        self.assertEqual(set(items), {"Hagelslag", "Pindakaas", "Sellotape (?)"})
        for info in items.values():
            self.assertIsNone(info.error)
        done = items["Hagelslag"].content
        todo = next(ical.parse(done).walk("VTODO"))
        self.assertEqual((todo.text("STATUS"), todo.text("PERCENT-COMPLETE")), ("COMPLETED", "100"))
        self.assertIsNotNone(todo.get("COMPLETED"))
        before = [x for x in TASKS_ORG.format(uid=uid).split("\r\n")
                  if not x.startswith(("STATUS:", "LAST-MODIFIED:", "DTSTAMP:"))]
        self.assertTrue(all(x in done.decode().split("\r\n") for x in before))
        self.assertEqual(items["Hagelslag"].meta["name"], uid)
        new = items["Pindakaas"]
        self.assertTrue(new.content.startswith(b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//stoeck-lists//"))
        self.assertEqual(vtodo.view(new.content).sort_order, 4)  # after the open task with order 3
        self.assertEqual(new.meta["name"], vtodo.view(new.content).uid)
        if ICS_DIR:
            os.makedirs(os.path.join(ICS_DIR, "local"), exist_ok=True)
            for title, info in items.items():
                with open(os.path.join(ICS_DIR, vtodo.view(info.content).uid + ".ics"), "wb") as f:
                    f.write(info.content)
            # the version Tasks.org had before the skill completed it (its "local" copy when it syncs)
            with open(os.path.join(ICS_DIR, "local", uid + ".ics"), "w") as f:
                f.write(TASKS_ORG.format(uid=uid))

    def test_changes_only(self):
        task_lists = TaskLists(login)
        task_lists.tasks(self.col)
        stoken = task_lists._cache[self.col]["stoken"]
        self.assertIsNotNone(stoken)
        items, again = task_lists.store.changes(self.col, stoken)
        self.assertEqual(items, [])


if __name__ == "__main__":
    unittest.main()
