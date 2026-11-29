"""Matching quality on realistic mangled transcriptions (tests/grocery_data.py); prints the hit rate."""

import unittest

from stoeck_lists import matching, phonetic
from stoeck_lists.matching import Matcher

from tests.grocery_data import PAIRS, VOCABULARY

MIN_HIT_RATE = 0.90  # of the pairs with an expected item
MAX_FALSE = 0  # wrong items picked (an unsure "(?)" is fine, a wrong item is not)


def run(matcher):
    hits, wrong, unsure, negatives_ok = [], [], [], 0
    for raw, want in PAIRS:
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
