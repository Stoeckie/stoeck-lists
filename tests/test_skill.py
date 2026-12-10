import datetime as dt
import json
import os
import tempfile
import unittest

from stoeck_lists import config, ical, vtodo
from stoeck_lists.etesync import CollectionInfo
from stoeck_lists.skill import Skill
from stoeck_lists.tasks import TaskLists

from tests.memstore import MemoryStore

NOW = dt.datetime(2026, 11, 29, 18, 0, tzinfo=dt.timezone.utc)


def slot(value, er=None, er_id=None, no_match=False):
    s = {"name": "x", "value": value, "confirmationStatus": "NONE"}
    if er:
        s["resolutions"] = {"resolutionsPerAuthority": [{
            "authority": "amzn1.er-authority.echo-sdk.amzn1.ask.skill.test.LIST_ITEM",
            "status": {"code": "ER_SUCCESS_MATCH"}, "values": [{"value": {"name": er, "id": er_id or "x"}}]}]}
    elif no_match:
        s["resolutions"] = {"resolutionsPerAuthority": [{
            "authority": "amzn1.er-authority.echo-sdk.amzn1.ask.skill.test.LIST_ITEM",
            "status": {"code": "ER_SUCCESS_NO_MATCH"}}]}
    return s


def intent(name, item=None, lst=None, attrs=None, user="amzn1.ask.account.A", locale="en-GB"):
    slots = {}
    if item is not None:
        slots["Item"] = item if isinstance(item, dict) else slot(item, no_match=True)
    if lst is not None:
        slots["List"] = lst if isinstance(lst, dict) else slot(lst, no_match=True)
    return {"version": "1.0",
            "session": {"new": attrs is None, "sessionId": "s", "attributes": attrs or {},
                        "application": {"applicationId": "skill"}, "user": {"userId": user}},
            "context": {"System": {"application": {"applicationId": "skill"}, "user": {"userId": user}}},
            "request": {"type": "IntentRequest", "requestId": "r", "timestamp": "2026-11-29T18:00:00Z",
                        "locale": locale, "intent": {"name": name, "confirmationStatus": "NONE", "slots": slots}}}


def speech(response):
    return response["response"]["outputSpeech"]["text"]


class SkillTest(unittest.TestCase):
    def setUp(self):
        self.store = MemoryStore()
        self.lidl = self.store.add_collection("Boodschappen Lidl")
        self.ah = self.store.add_collection("Boodschappen Albert Heijn")
        self.dj = self.store.add_collection("Packing list")
        self.ro = self.store.add_collection("Gedeeld alleen lezen", readonly=True)
        self.tmp = tempfile.TemporaryDirectory()
        self.log_file = os.path.join(self.tmp.name, "actions.jsonl")
        self.put(self.lidl, "Melk")
        self.put(self.lidl, "Kaas")
        self.put(self.lidl, "Brood", done=True)
        self.put(self.ah, "Pindakaas")
        self.task_lists = TaskLists(lambda: self.store, now=lambda: NOW)
        cols = [CollectionInfo(u, c["name"], {}, c["readonly"]) for u, c in self.store.cols.items()]
        lists, _ = config.merge_lists([], cols)
        vocab = [("Melk", 9), ("Kaas", 7), ("Brood", 6), ("Hagelslag", 5), ("Pindakaas", 4), ("Appelsap", 3),
                 ("Boter", 3), ("Eieren", 2), ("Koekjes", 2), ("Ketchup", 1), ("Ketjap", 1), ("Wc-papier", 1)]
        self.skill = Skill(lists, vocab, self.task_lists, {"hug a slack": "Hagelslag"}, self.log_file, now=lambda: NOW)

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, col, title, done=False, extra=""):
        uid, content = vtodo.new_vtodo(title, NOW - dt.timedelta(days=1))
        if extra:
            content = content.replace(b"END:VTODO", extra.encode() + b"\r\nEND:VTODO")
        if done:
            content = vtodo.complete(content, NOW - dt.timedelta(hours=1))
        return self.store.put(col, content, {"name": uid, "mtime": 1})

    def titles(self, col, open_only=True):
        out = []
        for info in self.store.live(col).values():
            v = vtodo.view(info.content)
            if v and (not open_only or not v.completed):
                out.append(v.title)
        return sorted(out)

    def log_lines(self):
        with open(self.log_file) as f:
            return [json.loads(line) for line in f]

    # ---- AddItem

    def test_add_with_entity_resolution(self):
        r = self.skill.handle(intent("AddItem", slot("hagel slag", er="Hagelslag"), "lidl"))
        self.assertEqual(speech(r), "Added Hagelslag to Boodschappen Lidl.")
        self.assertTrue(r["response"]["shouldEndSession"])
        self.assertEqual(self.titles(self.lidl), ["Hagelslag", "Kaas", "Melk"])
        entry = self.log_lines()[-1]
        self.assertEqual((entry["intent"], entry["list"], entry["raw"], entry["item"], entry["score"],
                          entry["method"], entry["result"]),
                         ("AddItem", "Boodschappen Lidl", "hagel slag", "Hagelslag", 1.0, "alexa", "added"))
        self.assertNotIn("amzn1", json.dumps(entry))  # the user id only as a short hash

    def test_add_with_own_matching(self):
        r = self.skill.handle(intent("AddItem", "appel sap", "appie"))
        self.assertEqual(speech(r), "Added Appelsap to Boodschappen Albert Heijn.")
        r = self.skill.handle(intent("AddItem", "boater", "albert heijn"))
        self.assertEqual(speech(r), "Added Boter to Boodschappen Albert Heijn.")
        self.assertEqual(self.titles(self.ah), ["Appelsap", "Boter", "Pindakaas"])
        self.assertEqual(self.log_lines()[-1]["method"][:5], "sound")

    def test_add_with_configured_synonym(self):
        r = self.skill.handle(intent("AddItem", "hug a slack", "lidl"))
        self.assertEqual(speech(r), "Added Hagelslag to Boodschappen Lidl.")

    def test_add_unknown_item_marked(self):
        r = self.skill.handle(intent("AddItem", "light bulbs", "lidl"))
        self.assertIn("question mark", speech(r))
        self.assertIn("Light bulbs (?)", self.titles(self.lidl))
        self.assertEqual(r["response"]["card"]["content"], "Added Light bulbs (?) to Boodschappen Lidl")
        # twice: not a second one
        r = self.skill.handle(intent("AddItem", "light bulbs", "lidl"))
        self.assertEqual(speech(r), "Light bulbs (?) is already on Boodschappen Lidl.")

    def test_ambiguous_is_not_guessed(self):
        r = self.skill.handle(intent("AddItem", "catch up", "lidl"))  # Ketchup or Ketjap
        self.assertIn("question mark", speech(r))
        self.assertIn("Catch up (?)", self.titles(self.lidl))

    def test_duplicate_open_item(self):
        before = len(self.store.writes)
        r = self.skill.handle(intent("AddItem", slot("milk", er="Melk"), "lidl"))
        self.assertEqual(speech(r), "Melk is already on Boodschappen Lidl.")
        r = self.skill.handle(intent("AddItem", "kaas", "lidl"))
        self.assertEqual(speech(r), "Kaas is already on Boodschappen Lidl.")
        self.assertEqual(len(self.store.writes), before)
        self.assertEqual(self.log_lines()[-1]["result"], "already there")

    def test_completed_item_is_added_again(self):
        r = self.skill.handle(intent("AddItem", "broad", "lidl"))
        self.assertEqual(speech(r), "Added Brood to Boodschappen Lidl.")
        self.assertEqual(self.titles(self.lidl), ["Brood", "Kaas", "Melk"])
        self.assertEqual(self.titles(self.lidl, open_only=False), ["Brood", "Brood", "Kaas", "Melk"])

    def test_new_item_goes_to_the_end_of_a_manually_sorted_list(self):
        self.put(self.dj, "Paspoort", extra="X-APPLE-SORT-ORDER:5")
        self.skill.handle(intent("AddItem", "oplader", "packing"))
        new = [i for i in self.store.live(self.dj).values() if vtodo.view(i.content).title.startswith("Oplader")]
        self.assertEqual(vtodo.view(new[0].content).sort_order, 6)
        self.assertEqual(new[0].meta["name"], vtodo.view(new[0].content).uid)

    def test_which_list(self):
        r = self.skill.handle(intent("AddItem", slot("hagelslag", er="Hagelslag")))
        self.assertEqual(speech(r), "Which list?")
        self.assertFalse(r["response"]["shouldEndSession"])
        self.assertIn("reprompt", r["response"])
        attrs = r["sessionAttributes"]
        r = self.skill.handle(intent("ListOnly", lst=slot("lidl"), attrs=attrs))
        self.assertEqual(speech(r), "Added Hagelslag to Boodschappen Lidl.")
        # the answer may also come as ItemOnly (Alexa cannot know which bare word it is)
        r = self.skill.handle(intent("AddItem", "koekjes"))
        r = self.skill.handle(intent("ItemOnly", item="appie", attrs=r["sessionAttributes"]))
        self.assertEqual(speech(r), "Added Koekjes to Boodschappen Albert Heijn.")

    def test_what_to_add(self):
        r = self.skill.handle(intent("AddItem", lst="lidl"))
        self.assertEqual(speech(r), "What should I add to Boodschappen Lidl?")
        r = self.skill.handle(intent("ItemOnly", item="eieren", attrs=r["sessionAttributes"]))
        self.assertEqual(speech(r), "Added Eieren to Boodschappen Lidl.")

    def test_unknown_list(self):
        r = self.skill.handle(intent("AddItem", "melk", "hardware store"))
        self.assertEqual(speech(r), "I don't know the list hardware store. Which list?")
        self.assertFalse(r["response"]["shouldEndSession"])
        r = self.skill.handle(intent("ListOnly", lst="lidl", attrs=r["sessionAttributes"]))
        self.assertEqual(speech(r), "Melk is already on Boodschappen Lidl.")

    def test_list_by_entity_resolution_id(self):
        r = self.skill.handle(intent("AddItem", "eieren", slot("lido", er="Boodschappen Lidl", er_id=self.lidl)))
        self.assertEqual(speech(r), "Added Eieren to Boodschappen Lidl.")

    def test_read_only_list_is_not_offered(self):
        r = self.skill.handle(intent("AddItem", "melk", "gedeeld alleen lezen"))
        self.assertIn("I don't know the list", speech(r))

    # ---- CheckItem

    def test_check_off(self):
        r = self.skill.handle(intent("CheckItem", "milk", "lidl"))
        self.assertEqual(speech(r), "Checked off Melk on Boodschappen Lidl.")
        self.assertEqual(self.titles(self.lidl), ["Kaas"])
        entry = self.log_lines()[-1]
        self.assertEqual((entry["intent"], entry["item"], entry["result"]), ("CheckItem", "Melk", "completed"))

    def test_check_off_unknown_on_list_offers_to_add(self):
        # Alexa heard "check off" where "add" was meant: offer to add a known item, yes adds, no does not
        r = self.skill.handle(intent("CheckItem", slot("brood", er="Brood"), "lidl"))
        self.assertEqual(speech(r), "Brood is not on Boodschappen Lidl. Shall I add it?")
        self.assertFalse(r["response"]["shouldEndSession"])
        attrs = r["sessionAttributes"]
        self.assertEqual(attrs["pending"]["intent"], "OfferAdd")
        r = self.skill.handle(intent("AMAZON.YesIntent", attrs=attrs))
        self.assertEqual(speech(r), "Added Brood to Boodschappen Lidl.")
        self.assertIn("Brood", self.titles(self.lidl))
        r = self.skill.handle(intent("CheckItem", slot("brood", er="Brood"), "appie"))
        attrs = r["sessionAttributes"]
        r = self.skill.handle(intent("AMAZON.NoIntent", attrs=attrs))
        self.assertEqual(speech(r), "Okay, I did not add it.")
        self.assertNotIn("Brood", self.titles(self.ah))
        results = [e["result"] for e in self.log_lines() if e["intent"] == "OfferAdd"]
        self.assertEqual(results, ["yes", "no"])

    def test_request_log_kept_three_days(self):
        import glob, os, datetime as dt
        folder = os.path.join(os.path.dirname(self.skill.log_file), "requests")
        os.makedirs(folder, exist_ok=True)
        for d in ("2026-11-20", "2026-11-27", "2026-11-28"):
            open(os.path.join(folder, f"requests-{d}.jsonl"), "w").close()
        self.skill.request_log_days = 3
        self.skill._now = lambda: dt.datetime(2026, 11, 29, 18, 0, tzinfo=dt.timezone.utc)
        self.skill.handle(intent("AddItem", slot("hug a slack", no_match=True), "lidl"))
        names = sorted(os.path.basename(f) for f in glob.glob(os.path.join(folder, "requests-*.jsonl")))
        self.assertEqual(names, ["requests-2026-11-27.jsonl", "requests-2026-11-28.jsonl", "requests-2026-11-29.jsonl"])
        rec = json.loads(open(os.path.join(folder, "requests-2026-11-29.jsonl")).read().splitlines()[-1])
        self.assertEqual((rec["type"], rec["intent"], rec["slots"]["Item"]["value"], rec["locale"]),
                         ("IntentRequest", "AddItem", "hug a slack", "en-GB"))
        self.assertTrue(rec["said"].startswith("Added Hagelslag"))
        self.assertNotIn("amzn1", json.dumps(rec))

    def test_yes_without_a_question(self):
        r = self.skill.handle(intent("AMAZON.YesIntent"))
        self.assertTrue(speech(r).startswith("Sorry, I didn't get that."))

    def test_check_off_matches_only_open_tasks_of_that_list(self):
        r = self.skill.handle(intent("CheckItem", slot("brood", er="Brood"), "lidl"))  # completed already
        self.assertEqual(speech(r), "Brood is not on Boodschappen Lidl. Shall I add it?")
        r = self.skill.handle(intent("CheckItem", "pinda casa", "lidl"))  # open, but on the other list
        self.assertEqual(speech(r), "Pindakaas is not on Boodschappen Lidl. Shall I add it?")
        r = self.skill.handle(intent("CheckItem", "pinda casa", "appie"))
        self.assertEqual(speech(r), "Checked off Pindakaas on Boodschappen Albert Heijn.")

    def test_check_off_keeps_unknown_properties(self):
        uid = self.put(self.lidl, "Hagelslag", extra="X-SOMETHING-ELSE;P=1:keep me\r\nCATEGORIES:ontbijt")
        before = self.store.cols[self.lidl]["items"][uid].content
        r = self.skill.handle(intent("CheckItem", "hug a slack", "lidl"))
        self.assertEqual(speech(r), "Checked off Hagelslag on Boodschappen Lidl.")
        after = self.store.cols[self.lidl]["items"][uid]
        todo = next(ical.parse(after.content).walk("VTODO"))
        self.assertEqual(todo.text("STATUS"), "COMPLETED")
        self.assertEqual(todo.text("PERCENT-COMPLETE"), "100")
        self.assertEqual(todo.get("X-SOMETHING-ELSE").raw, "X-SOMETHING-ELSE;P=1:keep me")
        kept = [x for x in before.split(b"\r\n") if not x.startswith((b"STATUS", b"LAST-MODIFIED", b"DTSTAMP"))]
        self.assertTrue(all(x in after.content.split(b"\r\n") for x in kept))
        self.assertGreater(after.meta["mtime"], 1)

    def test_check_off_unsure_item(self):
        self.put(self.lidl, "Light bulbs (?)")
        r = self.skill.handle(intent("CheckItem", "light bulbs", "lidl"))
        self.assertEqual(speech(r), "Checked off Light bulbs (?) on Boodschappen Lidl.")

    def test_check_without_list_finds_the_only_open_one(self):
        r = self.skill.handle(intent("CheckItem", slot("pindakaas", er="Pindakaas")))
        self.assertEqual(speech(r), "Checked off Pindakaas on Boodschappen Albert Heijn.")
        r = self.skill.handle(intent("CheckItem", "hug a slack"))  # not said exactly: ask
        self.assertEqual(speech(r), "Which list?")

    def test_check_after_tasks_org_changed_it(self):
        """The task was edited elsewhere after our listing: the conflict is retried on the new version."""
        self.skill.handle(intent("ReadList", lst="lidl"))  # cache filled
        uid = next(u for u, i in self.store.live(self.lidl).items() if vtodo.view(i.content).title == "Kaas")
        cached = next(t for t in self.task_lists.tasks(self.lidl) if t.item_uid == uid)
        edited = self.store.cols[self.lidl]["items"][uid].content.replace(b"SUMMARY:Kaas",
                                                                          b"SUMMARY:Kaas\r\nX-EDITED:yes")
        self.store.edit(self.lidl, uid, edited)
        self.task_lists.complete(self.lidl, cached)  # with the stale etag
        info = self.store.cols[self.lidl]["items"][uid]
        self.assertTrue(vtodo.view(info.content).completed)
        self.assertIn(b"X-EDITED:yes", info.content)

    def test_recurring_task_not_completed(self):
        self.put(self.lidl, "Vitamines", extra="RRULE:FREQ=WEEKLY")
        r = self.skill.handle(intent("CheckItem", "vitamines", "lidl"))
        self.assertEqual(speech(r), "Vitamines repeats. Please check it off in the app.")
        self.assertIn("Vitamines", self.titles(self.lidl))

    # ---- ReadList and the rest

    def test_read_list(self):
        r = self.skill.handle(intent("ReadList", lst="lidl"))
        self.assertEqual(speech(r), "Boodschappen Lidl has 2 items: Kaas and Melk.")
        r = self.skill.handle(intent("ReadList", lst="packing"))
        self.assertEqual(speech(r), "Packing list is empty.")
        r = self.skill.handle(intent("ReadList"))
        self.assertEqual(speech(r), "Which list?")

    def test_read_long_list_is_cut(self):
        for i in range(25):
            self.put(self.dj, f"Ding {i}")
        self.skill.read_max = 20
        r = self.skill.handle(intent("ReadList", lst="packing list"))
        self.assertTrue(speech(r).startswith("Packing list has 25 items: Ding 0, "), speech(r))
        self.assertTrue(speech(r).endswith(", and 5 more."))
        self.assertEqual(len(r["response"]["card"]["content"].splitlines()), 26)

    def test_builtins(self):
        r = self.skill.handle(intent("AMAZON.HelpIntent"))
        self.assertFalse(r["response"]["shouldEndSession"])
        self.assertIn("add hagelslag to Lidl", speech(r))
        self.assertEqual(speech(self.skill.handle(intent("AMAZON.StopIntent"))), "Okay.")
        self.assertEqual(speech(self.skill.handle(intent("AMAZON.CancelIntent"))), "Okay.")
        r = self.skill.handle(intent("AMAZON.FallbackIntent"))
        self.assertTrue(speech(r).startswith("Sorry, I didn't get that."))
        launch = intent("x")
        launch["request"] = {"type": "LaunchRequest", "requestId": "r", "timestamp": "2026-11-29T18:00:00Z"}
        self.assertFalse(self.skill.handle(launch)["response"]["shouldEndSession"])
        self.assertEqual(speech(self.skill.handle(launch)), "How can I help?")  # no list of commands on open
        ended = intent("x")
        ended["request"] = {"type": "SessionEndedRequest", "reason": "USER_INITIATED"}
        self.assertEqual(self.skill.handle(ended), {"version": "1.0", "response": {}})

    def test_allowed_users(self):
        self.skill.allowed_users = {"amzn1.ask.account.A"}
        r = self.skill.handle(intent("AddItem", "eieren", "lidl", user="amzn1.ask.account.B"))
        self.assertIn("not set up for your account", speech(r))
        self.assertNotIn("Eieren", self.titles(self.lidl))
        r = self.skill.handle(intent("AddItem", "eieren", "lidl", user="amzn1.ask.account.A"))
        self.assertEqual(speech(r), "Added Eieren to Boodschappen Lidl.")

    def test_store_failure_is_a_short_sorry(self):
        self.task_lists._connect = lambda: (_ for _ in ()).throw(RuntimeError("server down"))
        self.task_lists._store = None
        with self.assertLogs("stoeck_lists", "ERROR"):
            r = self.skill.handle(intent("AddItem", "eieren", "lidl"))
        self.assertIn("could not reach the lists", speech(r))
        self.assertEqual(self.log_lines()[-1]["result"], "error")

    def test_expired_session_logs_in_again(self):
        self.skill.handle(intent("ReadList", lst="lidl"))
        logins = []
        self.task_lists._connect = lambda: logins.append(1) or self.store
        self.store.fail_next = 1
        r = self.skill.handle(intent("AddItem", "eieren", "lidl"))
        self.assertEqual(speech(r), "Added Eieren to Boodschappen Lidl.")
        self.assertEqual(logins, [1])
        self.assertEqual(self.titles(self.lidl).count("Eieren"), 1)

    def test_lost_answer_of_an_upload_does_not_add_twice(self):
        """The upload went through but its answer got lost: the retry (after logging in again) adds nothing."""
        orig = self.store.commit

        def commit_then_fail(col, pending):
            orig(col, pending)
            self.store.commit = orig
            raise ConnectionError("connection reset")
        self.store.commit = commit_then_fail
        r = self.skill.handle(intent("AddItem", "eieren", "lidl"))
        self.assertEqual(speech(r), "Added Eieren to Boodschappen Lidl.")
        self.assertEqual(self.titles(self.lidl).count("Eieren"), 1)

    def test_only_changes_are_fetched(self):
        self.skill.handle(intent("ReadList", lst="lidl"))
        items = []
        orig = self.store.changes
        self.store.changes = lambda col, stoken: (lambda r: items.append(len(r[0])) or r)(orig(col, stoken))
        self.skill.handle(intent("ReadList", lst="lidl"))
        self.assertEqual(items, [0])

    def test_log_file_private(self):
        self.skill.handle(intent("ReadList", lst="lidl"))
        self.assertEqual(os.stat(self.log_file).st_mode & 0o777, 0o600)


class VocabularyTest(unittest.TestCase):
    def test_unique_titles_most_frequent_first(self):
        store = MemoryStore()
        a, b = store.add_collection("A"), store.add_collection("B")
        for col, title, done in [(a, "Melk", False), (a, "melk", True), (b, "Melk", True), (a, "Kaas", True),
                                 (b, "kaas", False), (b, "Hagelslag", False), (a, "Iets raars (?)", False),
                                 (a, "Een veel te lange titel die geen boodschap is maar een hele zin", False)]:
            uid, content = vtodo.new_vtodo(title, NOW)
            if done:
                content = vtodo.complete(content, NOW)
            store.put(col, content)
        store.put(a, b"not ical")
        store.put(a, b"x", {"type": "org.tasks.attachment", "mtime": 1})
        vocab = TaskLists(lambda: store).vocabulary([a, b], 100)
        self.assertEqual(vocab, [("Melk", 3), ("Kaas", 2), ("Hagelslag", 1)])
        self.assertEqual(TaskLists(lambda: store).vocabulary([a, b], 1), [("Melk", 3)])


class ListsConfigTest(unittest.TestCase):
    def test_default_synonyms(self):
        self.assertIn("lidl", config.default_synonyms("Boodschappen Lidl"))
        for s in ("appie", "albert heijn", "ah"):
            self.assertIn(s, config.default_synonyms("Boodschappen AH"))
        self.assertIn("market", config.default_synonyms("Boodschappen markt"))
        self.assertIn("other", config.default_synonyms("Boodschappen overig"))
        self.assertIn("to do together", config.default_synonyms("Toedoe samen"))
        self.assertIn("three d print", config.default_synonyms("3D print"))
        self.assertIn("packing list", config.default_synonyms("Packing list"))
        self.assertIn("packing list", config.default_synonyms("Holiday packing"))
        self.assertIn("departure checklist", config.default_synonyms("Departure checklist"))
        self.assertIn("ns delays", config.default_synonyms("NS delays"))
        self.assertIn("menu", config.default_synonyms("Menu"))

    def test_merge_keeps_hand_edits(self):
        old = [config.ListEntry("u1", "Boodschappen Lidl", ["lidl", "liedl"]),
               config.ListEntry("gone", "Oud", ["oud"])]
        cols = [CollectionInfo("u1", "Boodschappen Lidl", {}), CollectionInfo("u2", "Boodschappen AH", {}),
                CollectionInfo("u3", "Lidl extra", {})]
        lists, notes = config.merge_lists(old, cols)
        by = {e.uid: e for e in lists}
        self.assertEqual(by["u1"].synonyms, ["lidl", "liedl"])
        self.assertIn("appie", by["u2"].synonyms)
        self.assertNotIn("lidl", by["u3"].synonyms)  # taken by the first list
        self.assertIn("gone: 'Oud'", notes)
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "lists.json")
            config.save_lists(path, lists)
            self.assertEqual([(e.uid, e.synonyms) for e in config.load_lists(path)],
                             [(e.uid, e.synonyms) for e in lists])


if __name__ == "__main__":
    unittest.main()
