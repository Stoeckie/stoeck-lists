import contextlib
import io
import json
import os
import re
import tempfile
import unittest
from unittest import mock

from stoeck_lists import cli, config, model, vtodo
from stoeck_lists.tasks import TaskLists

from tests.grocery_data import VOCABULARY
from tests.memstore import MemoryStore
from tests.test_skill import NOW


class ModelTest(unittest.TestCase):
    def setUp(self):
        self.lists = [config.ListEntry("u1", "Boodschappen Lidl", config.default_synonyms("Boodschappen Lidl")),
                      config.ListEntry("u2", "3D print", config.default_synonyms("3D print")),
                      config.ListEntry("u3", "Alleen lezen", ["alleen lezen"], readonly=True)]
        self.vocab = [(v, 1) for v in VOCABULARY] + [("Raar ding (?)", 5), ("<script>", 1), ("Kaas", 1)]

    def test_model(self):
        m = model.interaction_model(self.lists, self.vocab, {"hug a slack": "Hagelslag", "x": "Not there"})
        lm = m["interactionModel"]["languageModel"]
        self.assertEqual(lm["invocationName"], "family lists")
        intents = {i["name"]: i for i in lm["intents"]}
        for name in ("AddItem", "CheckItem", "ReadList", "ListOnly", "ItemOnly", "AMAZON.HelpIntent",
                     "AMAZON.StopIntent", "AMAZON.CancelIntent", "AMAZON.FallbackIntent",
                     "AMAZON.NavigateHomeIntent"):
            self.assertIn(name, intents)
        for want in ("add {Item} to {List}", "put {Item} on {List}", "add {Item} to the {List} list",
                     "{Item} on {List}"):
            self.assertIn(want, intents["AddItem"]["samples"])
        for want in ("check off {Item} on {List}", "tick off {Item} from {List}", "remove {Item} from {List}",
                     "I bought {Item}"):
            self.assertIn(want, intents["CheckItem"]["samples"])
        self.assertIn("what is on {List}", intents["ReadList"]["samples"])
        self.assertIn("read {List}", intents["ReadList"]["samples"])
        # Alexa's rules: samples unique over all intents, no digits or punctuation but apostrophes, slots declared
        seen = set()
        for i in lm["intents"]:
            slots = {s["name"] for s in i.get("slots", [])}
            for s in i["samples"]:
                self.assertNotIn(s.lower(), seen, s)
                seen.add(s.lower())
                self.assertFalse(re.search(r"[0-9!?,;:\"]", s), s)
                self.assertTrue(set(re.findall(r"\{(\w+)\}", s)) <= slots, s)
        types = {t["name"]: t["values"] for t in lm["types"]}
        names = [v["name"]["value"] for v in types["LIST_NAME"]]
        self.assertEqual(names, ["Boodschappen Lidl", "3D print"])
        self.assertEqual(types["LIST_NAME"][0]["id"], "u1")
        self.assertIn("lidl", types["LIST_NAME"][0]["name"]["synonyms"])
        items = {v["name"]["value"]: v for v in types["LIST_ITEM"]}
        self.assertNotIn("Raar ding (?)", items)
        self.assertNotIn("<script>", items)
        self.assertEqual([v["name"]["value"] for v in types["LIST_ITEM"]].count("Kaas"), 1)
        self.assertIn("hug a slack", items["Hagelslag"]["name"]["synonyms"])
        self.assertIn("cheese", items["Kaas"]["name"]["synonyms"])
        # every spoken form leads to one value only
        spoken = [s for v in types["LIST_ITEM"] for s in [v["name"]["value"].lower()] + v["name"].get("synonyms", [])]
        self.assertEqual(len(spoken), len(set(spoken)))
        self.assertLess(len(types["LIST_ITEM"]), 10000)

    def test_all_locales_follow_alexas_rules(self):
        for locale in ("en-GB", "en-US", "nl-NL"):
            m = model.interaction_model(self.lists, self.vocab, {"hug a slack": "Hagelslag"}, locale=locale)
            self.assertEqual(model.check(m, locale), [], locale)
            json.loads(json.dumps(m, ensure_ascii=False))  # plain JSON
            lm = m["interactionModel"]["languageModel"]
            self.assertEqual({i["name"] for i in lm["intents"]},
                             set(model.BUILT_IN) | {"AddItem", "CheckItem", "ReadList", "ListOnly", "ItemOnly"})
            self.assertEqual([t["name"] for t in lm["types"]], ["LIST_NAME", "LIST_ITEM"])

    def test_dutch_model(self):
        m = model.interaction_model(self.lists, self.vocab, {"hug a slack": "Hagelslag"}, locale="nl-NL")
        lm = m["interactionModel"]["languageModel"]
        self.assertEqual(lm["invocationName"], "onze lijsten")
        intents = {i["name"]: i for i in lm["intents"]}
        for name, wants in {
            "AddItem": ["zet {Item} op {List}", "zet {Item} op de {List} lijst", "voeg {Item} toe aan {List}",
                        "{Item} op {List}"],
            "CheckItem": ["vink {Item} af op {List}", "{Item} is gekocht", "haal {Item} van {List}",
                          "streep {Item} af"],
            "ReadList": ["wat staat er op {List}", "lees {List} voor"],
        }.items():
            for want in wants:
                self.assertIn(want, intents[name]["samples"])
        self.assertEqual([s["type"] for s in intents["AddItem"]["slots"]], ["LIST_ITEM", "LIST_NAME"])
        types = {t["name"]: t["values"] for t in lm["types"]}
        items = {v["name"]["value"]: v for v in types["LIST_ITEM"]}
        self.assertNotIn("cheese", items["Kaas"]["name"].get("synonyms", []))  # no English words for nl-NL
        self.assertIn("hug a slack", items["Hagelslag"]["name"]["synonyms"])  # the configured ones stay
        lidl = types["LIST_NAME"][0]["name"]["synonyms"]
        for want in ("lidl", "de lidl", "lidl lijst"):
            self.assertIn(want, lidl)
        en = model.interaction_model(self.lists, self.vocab, {}, locale="en-GB")["interactionModel"]["languageModel"]
        self.assertEqual(en["types"][0], lm["types"][0])  # the same list ids and names

    def test_dutch_list_synonyms(self):
        for name, wants in {
            "Boodschappen Lidl": ["lidl"], "Boodschappen AH": ["appie", "albert heijn", "ah"], "Markt": ["markt"],
            "Overig": ["overig"], "Menu": ["menu"], "Toedoe samen": ["toedoe samen"], "3D print": ["3d print"],
            "Inpaklijst DJ": ["inpaklijst dj"], "David inpak": ["david inpak"],
            "Vertrek checklist": ["vertrek checklist"], "NS vertraging": ["ns vertraging"],
        }.items():
            syns = config.default_synonyms(name)
            for want in wants:
                self.assertIn(want, syns, name)
        # the English spoken names are still there for lists named in English
        self.assertIn("packing list dj", config.default_synonyms("Inpaklijst DJ"))
        self.assertIn("david packing", config.default_synonyms("David inpak"))

    def test_check_finds_broken_models(self):
        good = model.interaction_model(self.lists, self.vocab, {}, locale="nl-NL")

        def broken(change, locale="nl-NL"):
            m = json.loads(json.dumps(good))
            change(m["interactionModel"]["languageModel"])
            return " | ".join(model.check(m, locale))

        def intent_named(lm, name):
            return next(i for i in lm["intents"] if i["name"] == name)

        self.assertIn("one word", broken(lambda lm: lm.update(invocationName="gezinslijsten")))
        self.assertIn("lower case", broken(lambda lm: lm.update(invocationName="Onze Lijsten")))
        self.assertIn("article", broken(lambda lm: lm.update(invocationName="de lijsten")))
        self.assertIn("launch phrase", broken(lambda lm: lm.update(invocationName="open de lijsten")))
        self.assertIn("wake word", broken(lambda lm: lm.update(invocationName="alexa lijsten")))
        self.assertIn("also in AddItem",
                      broken(lambda lm: intent_named(lm, "CheckItem")["samples"].append("Zet {Item} op {List}")))
        self.assertIn("next to each other",
                      broken(lambda lm: intent_named(lm, "AddItem")["samples"].append("zet {Item} {List}")))
        self.assertIn("punctuation",
                      broken(lambda lm: intent_named(lm, "AddItem")["samples"].append("zet {Item} op 2 {List}?")))
        self.assertIn("undeclared slot",
                      broken(lambda lm: intent_named(lm, "ReadList")["samples"].append("lees {Item} voor")))
        self.assertIn("invocation name",
                      broken(lambda lm: intent_named(lm, "ReadList")["samples"].append("vraag onze lijsten {List}")))
        self.assertIn("leads to two values", broken(lambda lm: lm["types"][1]["values"][1]["name"].setdefault(
            "synonyms", []).append(lm["types"][1]["values"][0]["name"]["value"].lower())))
        self.assertIn("not defined", broken(lambda lm: lm["types"].pop()))

    def test_limit(self):
        many = [(f"Ding {i}", 1) for i in range(20000)]
        values = model.item_values(many, {}, 9000)
        self.assertEqual(len(values), 9000)


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = self.tmp.name
        with open(os.path.join(self.data, "config.json"), "w") as f:
            json.dump({"server": "http://127.0.0.1:1", "username": "house", "skill_id": "s",
                       "item_synonyms": {"hug a slack": "Hagelslag"}}, f)
        self.store = MemoryStore()
        self.lidl = self.store.add_collection("Boodschappen Lidl")
        self.ah = self.store.add_collection("Boodschappen AH")
        for col, title, done in [(self.lidl, "Melk", False), (self.lidl, "Hagelslag", True), (self.ah, "Melk", True),
                                 (self.ah, "Pindakaas", False)]:
            _, content = vtodo.new_vtodo(title, NOW)
            self.store.put(col, vtodo.complete(content, NOW) if done else content)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args):
        out = io.StringIO()
        with mock.patch.object(cli, "_task_lists", lambda settings: TaskLists(lambda: self.store)), \
                contextlib.redirect_stdout(out):
            code = cli.main(["--data", self.data, *args])
        return code, out.getvalue()

    def test_refresh_make_model_test_utterance(self):
        code, out = self.run_cli("refresh-lists")
        self.assertEqual(code, 0, out)
        self.assertIn("2 lists", out)
        self.assertIn("Boodschappen AH: boodschappen ah, ah, appie", out)
        self.assertEqual(config.load_vocabulary(os.path.join(self.data, "vocabulary.json")),
                         [("Melk", 2), ("Hagelslag", 1), ("Pindakaas", 1)])
        code, out = self.run_cli("make-model")
        self.assertEqual(code, 0, out)
        for locale, invocation in (("en-GB", "family lists"), ("en-US", "family lists"), ("nl-NL", "onze lijsten")):
            with open(os.path.join(self.data, "model", f"{locale}.json")) as f:
                m = json.load(f)
            self.assertEqual(m["interactionModel"]["languageModel"]["invocationName"], invocation)
            self.assertEqual(model.check(m, locale), [])
        self.assertIn("LIST_ITEM 3 values", out)
        self.assertNotIn("warning", out)
        code, out = self.run_cli("test-utterance", "hug and slug", "lidl")
        self.assertEqual(code, 0)
        self.assertIn("list 'lidl': Boodschappen Lidl", out)
        self.assertIn("'Hagelslag'", out)
        code, out = self.run_cli("test-utterance", "pinda casa", "appie", "--live")
        self.assertIn("add  'pinda casa': 'Pindakaas'", out)
        self.assertIn("Pindakaas is already open on Boodschappen AH", out)
        self.assertIn("check 'pinda casa' against the 1 open tasks: 'Pindakaas'", out)
        code, out = self.run_cli("test-utterance", "pindakas", "appie", "--locale", "nl-NL")
        self.assertIn("add  'pindakas': 'Pindakaas'", out)
        code, out = self.run_cli("test-utterance", "hug and slug", "lidl", "--locale", "nl-NL")
        self.assertIn("no clear match", out)  # English sound rules are off for Dutch
        code, out = self.run_cli("test-utterance", "melk", "nowhere")
        self.assertEqual(code, 1)
        self.assertIn("NOT FOUND", out)

    def test_bad_config(self):
        with open(os.path.join(self.data, "config.json"), "w") as f:
            json.dump({"server": "x", "pasword_file": "typo"}, f)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(cli.main(["--data", self.data, "refresh-lists"]), 2)
        self.assertIn("unknown settings pasword_file", err.getvalue())

    def test_password_file_must_be_private(self):
        path = os.path.join(self.data, "pw")
        with open(path, "w") as f:
            f.write("secret\n")
        os.chmod(path, 0o644)
        s = config.Settings(data_dir=self.data, password_file=path)
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(config.ConfigError, "chmod 600"):
                s.password()
            os.chmod(path, 0o600)
            self.assertEqual(s.password(), "secret")
        with mock.patch.dict(os.environ, {config.PASSWORD_ENV: "from-env"}):
            self.assertEqual(s.password(), "from-env")


if __name__ == "__main__":
    unittest.main()


class MergeHistoryTest(__import__("unittest").TestCase):
    def test_merge(self):
        from stoeck_lists.cli import merge_history
        got = merge_history([("Melk", 2), ("Kaas", 1)], [("melk", 5), ("Hagelslag", 3), ("  ", 9)], 10)
        self.assertEqual(got, [("Melk", 7), ("Hagelslag", 3), ("Kaas", 1)])
        self.assertEqual(merge_history([("a", 1)], [("b", 2)], 1), [("b", 2)])


class ListWeightsTest(__import__("unittest").TestCase):
    def test_weights(self):
        from types import SimpleNamespace as NS
        from stoeck_lists.cli import list_weights
        cols = [NS(uid="a", name="Boodschappen Lidl"), NS(uid="b", name="Boodschappen @Appie"), NS(uid="c", name="Menu")]
        self.assertEqual(list_weights(cols, {"lidl": 100, "appie": 10}), {"a": 100, "b": 10})
