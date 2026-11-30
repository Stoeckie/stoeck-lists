"""Matching quality on realistic mangled transcriptions (tests/grocery_data.py); prints the hit rate."""

import unittest

from stoeck_lists import matching, phonetic
from stoeck_lists.matching import Matcher

from tests.grocery_data import PAIRS, VOCABULARY
from tests.grocery_data_nl import PAIRS_NL

MIN_HIT_RATE = 0.90  # of the pairs with an expected item
MAX_FALSE = 0  # wrong items picked (an unsure "(?)" is fine, a wrong item is not)


def run(matcher, pairs=PAIRS):
    hits, wrong, unsure, negatives_ok = [], [], [], 0
    for raw, want in pairs:
        got = matcher.match(raw).item
        if want is None:
            negatives_ok += got is None
            if got is not None:
                wrong.append((raw, got, want))
        elif got == want:
            hits.append(raw)
        elif got is None:
            unsure.append((raw, want))
        else:
            wrong.append((raw, got, want))
    return hits, wrong, unsure, negatives_ok


class MatchingQualityTest(unittest.TestCase):
    def test_hit_rate(self):
        positives = sum(1 for _, w in PAIRS if w is not None)
        negatives = len(PAIRS) - positives
        hits, wrong, unsure, neg_ok = run(Matcher(VOCABULARY))
        rate = len(hits) / positives
        print(f"\nmatching: {len(hits)}/{positives} mangled transcriptions found ({rate:.0%}), "
              f"{len(unsure)} left unsure (added with ' (?)'), {len(wrong)} wrong; "
              f"{neg_ok}/{negatives} unknown items correctly not matched; vocabulary {len(VOCABULARY)} items")
        if unsure:
            print("  unsure: " + ", ".join(f"{r!r} (wanted {w})" for r, w in unsure))
        if wrong:
            print("  WRONG: " + ", ".join(f"{r!r} -> {g} (wanted {w})" for r, g, w in wrong))
        self.assertGreaterEqual(rate, MIN_HIT_RATE)
        self.assertLessEqual(len(wrong), MAX_FALSE)

    def test_hit_rate_without_the_english_word_list(self):
        positives = sum(1 for _, w in PAIRS if w is not None)
        hits, wrong, unsure, _ = run(Matcher(VOCABULARY, translate=False))
        print(f"\nmatching without the English-Dutch word list: {len(hits)}/{positives} "
              f"({len(hits) / positives:.0%}), {len(wrong)} wrong")
        self.assertGreaterEqual(len(hits) / positives, 0.85)

    def test_examples_of_the_task(self):
        m = Matcher(VOCABULARY)
        for raw, want in [("hug a slack", "Hagelslag"), ("cause", "Kaas"), ("milk", "Melk"), ("brood", "Brood"),
                          ("broad", "Brood"), ("pinda casa", "Pindakaas"), ("appelsap", "Appelsap")]:
            self.assertEqual(m.match(raw).item, want, raw)


class DutchMatchingQualityTest(unittest.TestCase):
    """nl-NL: the recognizer writes Dutch; forms, spelling variants and typos (tests/grocery_data_nl.py)."""

    def test_hit_rate(self):
        positives = sum(1 for _, w in PAIRS_NL if w is not None)
        negatives = len(PAIRS_NL) - positives
        hits, wrong, unsure, neg_ok = run(Matcher(VOCABULARY, lang="nl"), PAIRS_NL)
        rate = len(hits) / positives
        print(f"\nmatching (nl-NL): {len(hits)}/{positives} Dutch transcriptions found ({rate:.0%}), "
              f"{len(unsure)} unsure, {len(wrong)} wrong; {neg_ok}/{negatives} unknown items not matched")
        if unsure:
            print("  unsure: " + ", ".join(f"{r!r} (wanted {w})" for r, w in unsure))
        if wrong:
            print("  WRONG: " + ", ".join(f"{r!r} -> {g} (wanted {w})" for r, g, w in wrong))
        self.assertGreaterEqual(rate, MIN_HIT_RATE)
        self.assertLessEqual(len(wrong), MAX_FALSE)

    def test_english_rules_are_off(self):
        m = Matcher(VOCABULARY, lang="nl")
        self.assertIsNone(m.match("cheese").item)  # no English word list
        self.assertIsNone(m.match("hug a slack").item)  # no English sound key
        self.assertEqual(Matcher(VOCABULARY).match("hug a slack").item, "Hagelslag")
        r = m.match("hagelslg")
        self.assertEqual(r.item, "Hagelslag")
        self.assertNotIn("sound-en", [h for _, _, h in r.candidates])

    def test_configured_synonyms_still_apply(self):
        m = Matcher(VOCABULARY, {"hagel": "Hagelslag"}, lang="nl")
        self.assertEqual((m.match("hagel").item, m.match("hagel").method), ("Hagelslag", "synonym"))

    def test_forms(self):
        f = matching.dutch_forms
        for a, b in [("tomaat", "tomaten"), ("appel", "appels"), ("kroket", "kroketten"), ("druif", "druiven"),
                     ("ui", "uien"), ("broodje", "broodjes"), ("mango", "mangos"), ("citroen", "citroenen"),
                     ("champignon", "champignons"), ("noot", "noten"), ("kaas", "kazen")]:
            self.assertEqual(f(a)[0], f(b)[0], (a, b))
        self.assertNotEqual(f("broodje")[0], f("brood")[0])
        self.assertEqual(f("broodje")[1], f("brood")[1])
        self.assertEqual(f("bolletje")[1], f("bol")[1])
        self.assertNotEqual(f("kaars")[0], f("kaas")[0])

    def test_plural_beats_diminutive(self):
        # Brood more frequent and on the list, still "broodje" is Broodjes
        m = Matcher([("Brood", 9), ("Broodjes", 1)], lang="nl")
        self.assertEqual(m.match("broodje", boost={"Brood"}).item, "Broodjes")
        self.assertEqual(m.match("broodjes").method, "exact")
        self.assertEqual(Matcher(["Worst", "Rookworst"], lang="nl").match("worstje").item, "Worst")

    def test_dutch_fillers(self):
        self.assertEqual(matching.clean("een pak melk", "nl"), "melk")
        self.assertEqual(matching.clean("nog wat kaas", "nl"), "kaas")
        self.assertEqual(matching.clean("een", "nl"), "een")
        self.assertEqual(matching.clean("some milk", "nl"), "some milk")
        self.assertEqual(Matcher(["Melk"], lang="nl").match("een fles melk").item, "Melk")


class MatcherTest(unittest.TestCase):
    def test_exact_and_compact(self):
        m = Matcher(["Pindakaas", "Wc-papier", "Jus d'orange"])
        self.assertEqual(m.match("pinda kaas").method, "exact")
        self.assertEqual(m.match("WC papier").item, "Wc-papier")
        self.assertEqual(m.match("jus dorange").item, "Jus d'orange")

    def test_fillers(self):
        m = Matcher(VOCABULARY)
        self.assertEqual(m.match("some milk").item, "Melk")
        self.assertEqual(m.match("a bag of broad").item, "Brood")

    def test_synonyms_from_config(self):
        m = Matcher(VOCABULARY, {"hugger slugger": "Hagelslag"})
        r = m.match("Hugger Slugger")
        self.assertEqual((r.item, r.method), ("Hagelslag", "synonym"))

    def test_translation_only_for_items_in_the_vocabulary(self):
        self.assertEqual(Matcher(["Kaas"]).match("cheese").method, "translation")
        self.assertIsNone(Matcher(["Melk"]).match("cheese").item)

    def test_close_candidates_are_not_guessed(self):
        r = Matcher(["Ketchup", "Ketjap"]).match("catch up")
        self.assertIsNone(r.item)
        self.assertEqual({r.candidates[0][0], r.runner_up}, {"Ketchup", "Ketjap"})

    def test_frequent_items_win_ties(self):
        a = Matcher([("Peren", 10), ("Peper", 1)]).match("pairen")
        self.assertEqual(a.candidates[0][0], "Peren")

    def test_empty(self):
        self.assertIsNone(Matcher([]).match("melk").item)
        self.assertIsNone(Matcher(VOCABULARY).match("  ").item)


class PhoneticTest(unittest.TestCase):
    def test_keys(self):
        self.assertEqual(phonetic.dutch_key("Hagelslag"), ("H", "A", "X", "E", "L", "S", "L", "A", "X"))
        self.assertEqual(phonetic.english_key("cause"), ("K", "O", "S"))
        self.assertEqual(phonetic.dutch_key("Kaas"), ("K", "A", "S"))
        self.assertEqual(phonetic.dutch_key("Broodje"), ("B", "R", "O", "TJ", "@"))
        self.assertEqual(phonetic.dutch_key("Spruitjes")[:4], ("S", "P", "R", "UI"))
        self.assertEqual(phonetic.english_key("lime"), ("L", "AI", "M"))
        self.assertEqual(phonetic.dutch_key("Lijm"), ("L", "AI", "M"))

    def test_similarity(self):
        self.assertEqual(phonetic.similarity(("K", "A", "S"), ("K", "A", "S")), 1.0)
        self.assertGreater(phonetic.similarity(phonetic.english_key("milk"), phonetic.dutch_key("melk")), 0.85)
        self.assertLess(phonetic.similarity(phonetic.english_key("milk"), phonetic.dutch_key("kaas")), 0.5)

    def test_clean(self):
        self.assertEqual(matching.clean("Some  Hagelslag!"), "hagelslag")
        self.assertEqual(matching.clean("the"), "the")


if __name__ == "__main__":
    unittest.main()
