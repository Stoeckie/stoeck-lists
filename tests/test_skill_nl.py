"""The skill for nl-NL requests: Dutch answers, Dutch matching; en-* requests stay English."""

import unittest

from tests import test_skill as en  # not SkillTest by name: unittest would run it here again
from tests.test_skill import intent, slot, speech


def nl(name, item=None, lst=None, attrs=None, **kw):
    return intent(name, item, lst, attrs, locale="nl-NL", **kw)


class DutchSkillTest(unittest.TestCase):
    # the same family, lists and vocabulary as the English tests (Melk, Kaas open on Lidl, Brood done there;
    # Pindakaas on Albert Heijn; Packing list empty)
    setUp = en.SkillTest.setUp
    tearDown = en.SkillTest.tearDown
    put = en.SkillTest.put
    titles = en.SkillTest.titles
    log_lines = en.SkillTest.log_lines

    # ---- AddItem

    def test_added(self):
        r = self.skill.handle(nl("AddItem", slot("hagelslag", er="Hagelslag"), "lidl"))
        self.assertEqual(speech(r), "Hagelslag staat op Boodschappen Lidl.")
        self.assertTrue(r["response"]["shouldEndSession"])
        self.assertEqual(self.titles(self.lidl), ["Hagelslag", "Kaas", "Melk"])
        self.assertEqual(self.log_lines()[-1]["result"], "added")

    def test_added_by_own_matching_of_dutch_forms(self):
        self.skill.set_vocabulary(self.skill.vocabulary + [("Bananen", 2), ("Broodjes", 2), ("Worst", 1)])
        for raw, want in [("banaan", "Bananen"), ("broodje", "Broodjes"), ("worstje", "Worst"),
                          ("een pak appelsap", "Appelsap"), ("pindakas", "Pindakaas"), ("hagelsag", "Hagelslag")]:
            r = self.skill.handle(nl("AddItem", raw, "lidl"))
            self.assertEqual(speech(r), f"{want} staat op Boodschappen Lidl.", raw)
        self.assertIn(self.log_lines()[-1]["method"], ("text", "form", "sound-nl"))

    def test_already_there(self):
        r = self.skill.handle(nl("AddItem", "melk", "de lidl"))
        self.assertEqual(speech(r), "Melk stond al op Boodschappen Lidl.")
        r = self.skill.handle(nl("AddItem", slot("kaas", er="Kaas"), slot("lidl", er="Boodschappen Lidl")))
        self.assertEqual(speech(r), "Kaas stond al op Boodschappen Lidl.")
        self.assertEqual(self.titles(self.lidl), ["Kaas", "Melk"])

    def test_unsure_item(self):
        r = self.skill.handle(nl("AddItem", "gloeilampen", "lidl"))
        self.assertEqual(speech(r), "Ik weet niet zeker wat je bedoelt, ik heb 'Gloeilampen (?)' op Boodschappen "
                                    "Lidl gezet.")
        self.assertEqual(r["response"]["card"]["title"], "Onze lijsten")
        self.assertIn("Gloeilampen (?)", self.titles(self.lidl))
        r = self.skill.handle(nl("AddItem", "gloeilampen", "lidl"))
        self.assertEqual(speech(r), "Gloeilampen (?) stond al op Boodschappen Lidl.")

    def test_english_rules_are_not_used_for_dutch(self):
        # "cheese" is Kaas for the English recognizer only; a Dutch one wrote an English word on purpose
        r = self.skill.handle(nl("AddItem", "cheese", "appie"))
        self.assertIn("'Cheese (?)'", speech(r))
        r = self.skill.handle(intent("AddItem", "cheese", "appie"))
        self.assertEqual(speech(r), "Added Kaas to Boodschappen Albert Heijn.")

    def test_which_list(self):
        r = self.skill.handle(nl("AddItem", slot("hagelslag", er="Hagelslag")))
        self.assertEqual(speech(r), "Welke lijst?")
        self.assertFalse(r["response"]["shouldEndSession"])
        self.assertEqual(r["response"]["reprompt"]["outputSpeech"]["text"], "Welke lijst? Bijvoorbeeld Lidl of Appie.")
        r = self.skill.handle(nl("ListOnly", lst=slot("de lidl"), attrs=r["sessionAttributes"]))
        self.assertEqual(speech(r), "Hagelslag staat op Boodschappen Lidl.")

    def test_what_to_add(self):
        r = self.skill.handle(nl("AddItem", lst="lidl"))
        self.assertEqual(speech(r), "Wat moet ik op Boodschappen Lidl zetten?")
        r = self.skill.handle(nl("ItemOnly", item="eieren", attrs=r["sessionAttributes"]))
        self.assertEqual(speech(r), "Eieren staat op Boodschappen Lidl.")

    def test_unknown_list(self):
        r = self.skill.handle(nl("AddItem", "melk", "bouwmarkt"))
        self.assertEqual(speech(r), "Ik ken de lijst bouwmarkt niet. Welke lijst?")

    def test_dutch_list_synonyms(self):
        for spoken in ("lidl", "de lidl", "lidl lijst"):
            entry, _ = self.skill.resolve_list({"value": spoken})
            self.assertEqual(entry.name, "Boodschappen Lidl", spoken)
        self.skill._lang = "nl"
        for spoken, want in [("appie", "Boodschappen Albert Heijn"), ("albert heijn", "Boodschappen Albert Heijn"),
                             ("ah", "Boodschappen Albert Heijn"), ("inpaklijst", "Packing list"),
                             ("de appie", "Boodschappen Albert Heijn"), ("de inpaklijst", "Packing list")]:
            entry, _ = self.skill.resolve_list({"value": spoken})
            self.assertEqual(entry.name if entry else None, want, spoken)

    # ---- CheckItem

    def test_checked(self):
        r = self.skill.handle(nl("CheckItem", "melk", "lidl"))
        self.assertEqual(speech(r), "Melk is afgevinkt op Boodschappen Lidl.")
        self.assertEqual(self.titles(self.lidl), ["Kaas"])

    def test_check_dutch_forms_and_typos_against_open_tasks(self):
        self.put(self.lidl, "Bananen")
        self.put(self.lidl, "Broodjes")
        for raw, want in [("banaan", "Bananen"), ("broodje", "Broodjes"), ("kaaas", "Kaas")]:
            r = self.skill.handle(nl("CheckItem", raw, "lidl"))
            self.assertEqual(speech(r), f"{want} is afgevinkt op Boodschappen Lidl.", raw)

    def test_bought_without_list(self):
        r = self.skill.handle(nl("CheckItem", "pindakaas"))
        self.assertEqual(speech(r), "Pindakaas is afgevinkt op Boodschappen Albert Heijn.")
        r = self.skill.handle(nl("CheckItem", "brood"))  # open nowhere
        self.assertEqual(speech(r), "Welke lijst?")

    def test_not_found_and_empty(self):
        r = self.skill.handle(nl("CheckItem", slot("brood", er="Brood"), "lidl"))
        self.assertEqual(speech(r), "Brood staat niet op Boodschappen Lidl. Zal ik het erop zetten?")
        r = self.skill.handle(nl("CheckItem", "melk", "inpaklijst"))
        self.assertEqual(speech(r), "Packing list is leeg.")
        r = self.skill.handle(nl("CheckItem", lst="lidl"))
        self.assertEqual(speech(r), "Wat moet ik afvinken op Boodschappen Lidl?")

    def test_recurring(self):
        self.put(self.lidl, "Vitamines", extra="RRULE:FREQ=WEEKLY")
        r = self.skill.handle(nl("CheckItem", "vitamines", "lidl"))
        self.assertEqual(speech(r), "Vitamines herhaalt zich. Vink het af in de app.")

    # ---- ReadList and the rest

    def test_read_list(self):
        r = self.skill.handle(nl("ReadList", lst="lidl"))
        self.assertEqual(speech(r), "Op Boodschappen Lidl staan 2 dingen: Kaas en Melk.")
        r = self.skill.handle(nl("ReadList", lst="albert heijn"))
        self.assertEqual(speech(r), "Op Boodschappen Albert Heijn staat 1 ding: Pindakaas.")
        r = self.skill.handle(nl("ReadList", lst="packing"))
        self.assertEqual(speech(r), "Packing list is leeg.")
        r = self.skill.handle(nl("ReadList"))
        self.assertEqual(speech(r), "Welke lijst?")

    def test_read_long_list(self):
        for i in range(25):
            self.put(self.dj, f"Ding {i}")
        r = self.skill.handle(nl("ReadList", lst="packing"))
        self.assertTrue(speech(r).startswith("Op Packing list staan 25 dingen: Ding 0, "), speech(r))
        self.assertTrue(speech(r).endswith(", en nog 5."), speech(r))

    def test_builtins_and_launch(self):
        r = self.skill.handle(nl("AMAZON.HelpIntent"))
        self.assertEqual(speech(r), "Je kunt zeggen: zet hagelslag op Lidl, vink melk af op Appie, of: wat staat er "
                                    "op Lidl. Wat wil je doen?")
        self.assertFalse(r["response"]["shouldEndSession"])
        for name in ("AMAZON.StopIntent", "AMAZON.CancelIntent", "AMAZON.NavigateHomeIntent"):
            self.assertEqual(speech(self.skill.handle(nl(name))), "Oké, tot ziens.")
        r = self.skill.handle(nl("AMAZON.FallbackIntent"))
        self.assertTrue(speech(r).startswith("Sorry, dat heb ik niet begrepen. Je kunt zeggen"))
        launch = nl("x")
        launch["request"] = {"type": "LaunchRequest", "requestId": "r", "timestamp": "2026-11-29T18:00:00Z",
                             "locale": "nl-NL"}
        r = self.skill.handle(launch)
        self.assertEqual(speech(r), "Wat wil je doen?")
        self.assertIn("Je kunt zeggen", r["response"]["reprompt"]["outputSpeech"]["ssml"] if "ssml" in r["response"]["reprompt"]["outputSpeech"] else r["response"]["reprompt"]["outputSpeech"]["text"])
        self.assertFalse(r["response"]["shouldEndSession"])

    def test_not_allowed_and_error(self):
        self.skill.allowed_users = {"amzn1.ask.account.A"}
        r = self.skill.handle(nl("AddItem", "eieren", "lidl", user="amzn1.ask.account.B"))
        self.assertEqual(speech(r), "Sorry, deze skill is niet ingesteld voor jouw account.")
        self.task_lists._connect = lambda: (_ for _ in ()).throw(RuntimeError("server down"))
        self.task_lists._store = None
        with self.assertLogs("stoeck_lists", "ERROR"):
            r = self.skill.handle(nl("AddItem", "eieren", "lidl"))
        self.assertEqual(speech(r), "Sorry, ik kan de lijsten nu niet bereiken. Probeer het later nog eens.")

    def test_locale_per_request(self):
        r = self.skill.handle(nl("ReadList", lst="lidl"))
        self.assertTrue(speech(r).startswith("Op "))
        for locale in ("en-GB", "en-US"):
            r = self.skill.handle(intent("ReadList", lst="lidl", locale=locale))
            self.assertEqual(speech(r), "Boodschappen Lidl has 2 items: Kaas and Melk.", locale)
        r = self.skill.handle(intent("ReadList", lst="lidl", locale=None))  # no locale: English
        self.assertTrue(speech(r).startswith("Boodschappen Lidl has"))


if __name__ == "__main__":
    unittest.main()
