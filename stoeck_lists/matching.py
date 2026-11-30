"""Which Dutch item did the English speech recognizer mean?

Candidates are scored on three things and the best of them counts:
- the text itself (normalized, also without spaces: "pinda kaas" = "Pindakaas"),
- the sound: the transcription read as English against the item read as Dutch (see phonetic.py), and the
  transcription read as Dutch too (a recognizer that wrote "brood" spells it the Dutch way),
- a small English-Dutch word list for groceries said in English ("cheese" -> Kaas), only for items in the vocabulary.
A best candidate is taken when its score is high enough and clearly ahead of the next one; otherwise the caller adds
the transcription itself, marked with " (?)".

For Dutch requests (lang "nl", the nl-NL recognizer writes Dutch) the English sound key and the English word list are
not used: the text, the Dutch sound key and Dutch word forms count (plural and singular, diminutive -je/-tje,
"banaan" = Bananen, "broodje" = Broodjes, "worstje" = Worst).
"""

from __future__ import annotations

import difflib
import math
import re
from dataclasses import dataclass, field

from . import phonetic

# A candidate is taken when it scores at least THRESHOLD and is MARGIN ahead of the next one, or, with a lower score,
# when it is far ahead of everything else (LOW_THRESHOLD, LOW_MARGIN).
THRESHOLD = 0.78
MARGIN = 0.05
LOW_THRESHOLD = 0.70
LOW_MARGIN = 0.12
UNSURE = " (?)"

FILLERS = re.compile(r"^(?:(?:some|a|an|the|more|extra|new|another|a few|a bit of|a bag of|a pack of|a box of|"
                     r"a bottle of|a jar of|a can of|bag of|pack of|box of|bottle of|jar of|can of)\s+)+")

FILLERS_NL = re.compile(r"^(?:(?:een|wat|nog|nog wat|nog een|meer|extra|de|het|nieuwe|nieuw|een paar|een beetje|"
                        r"pak|zak|fles|flesje|pot|potje|blik|blikje|doos|doosje|bak|bakje|krat|tube|rol|"
                        r"stuk|stukje|bos|bosje|kilo|pond|ons|liter)\s+)+")

# Dutch word forms: STEM_SCORE when plural/singular forms meet ("tomaat" = "tomaten", "broodje" = "broodjes"),
# DIMINUTIVE_SCORE when only the diminutive is the difference ("worstje" = "worst"). Below 1.0, so that an
# exactly said item always wins, and 0.10 apart so that "broodje" goes to Broodjes rather than Brood even when
# Brood is more frequent and on that list (frequency and list bonus together are at most 0.04).
STEM_SCORE = 0.95
DIMINUTIVE_SCORE = 0.85

# English words people may just say instead of the Dutch item (singular and plural forms where they differ)
ENGLISH_DUTCH = {
    "milk": "melk", "cheese": "kaas", "bread": "brood", "butter": "boter", "eggs": "eieren", "egg": "eieren",
    "apples": "appels", "apple": "appels", "apple juice": "appelsap", "orange juice": "jus d orange",
    "oranges": "sinaasappels", "orange": "sinaasappels", "bananas": "bananen", "banana": "bananen",
    "pears": "peren", "pear": "peren", "grapes": "druiven", "strawberries": "aardbeien", "lemon": "citroen",
    "lemons": "citroenen", "potatoes": "aardappels", "potato": "aardappels", "onions": "uien", "onion": "uien",
    "garlic": "knoflook", "carrots": "wortels", "carrot": "wortels", "tomatoes": "tomaten", "tomato": "tomaten",
    "cucumber": "komkommer", "lettuce": "sla", "spinach": "spinazie", "mushrooms": "champignons",
    "peppers": "paprika", "pepper": "peper", "salt": "zout", "sugar": "suiker", "flour": "bloem", "rice": "rijst",
    "pasta": "pasta", "coffee": "koffie", "tea": "thee", "water": "water", "beer": "bier", "wine": "wijn",
    "chicken": "kip", "minced meat": "gehakt", "mince": "gehakt", "sausage": "worst", "sausages": "worstjes",
    "bacon": "spek", "ham": "ham", "fish": "vis", "salmon": "zalm", "yoghurt": "yoghurt", "yogurt": "yoghurt",
    "custard": "vla", "cream": "room", "whipped cream": "slagroom", "peanut butter": "pindakaas",
    "chocolate sprinkles": "hagelslag", "sprinkles": "hagelslag", "jam": "jam", "honey": "honing",
    "cookies": "koekjes", "biscuits": "koekjes", "crisps": "chips", "chips": "chips", "nuts": "noten",
    "toilet paper": "wc papier", "kitchen roll": "keukenrol", "washing up liquid": "afwasmiddel",
    "detergent": "wasmiddel", "soap": "zeep", "toothpaste": "tandpasta", "shampoo": "shampoo",
    "bin bags": "vuilniszakken", "rolls": "broodjes", "bread rolls": "broodjes", "oil": "olie", "olive oil": "olijfolie",
    "vinegar": "azijn", "mustard": "mosterd", "mayonnaise": "mayonaise", "ketchup": "ketchup", "beans": "bonen",
    "green beans": "sperziebonen", "peas": "erwten", "cauliflower": "bloemkool", "broccoli": "broccoli",
    "leek": "prei", "cabbage": "kool", "red cabbage": "rode kool", "ice cream": "ijs", "ice": "ijs",
    "batteries": "batterijen", "candles": "kaarsen", "flowers": "bloemen", "porridge": "havermout",
    "oats": "havermout", "muesli": "muesli", "cereal": "cornflakes", "soup": "soep", "sauce": "saus",
    "herring": "haring", "liquorice": "drop", "licorice": "drop", "pancakes": "pannenkoeken", "cake": "cake",
    "cinnamon": "kaneel", "nutmeg": "nootmuskaat", "milk chocolate": "melkchocolade", "chocolate": "chocolade",
}


@dataclass
class Match:
    item: str | None  # the chosen vocabulary entry, or None
    score: float
    method: str
    runner_up: str | None = None
    runner_up_score: float = 0.0
    candidates: list[tuple[str, float, str]] = field(default_factory=list)


def clean(raw: str, lang: str = "en") -> str:
    """The transcription without filler words in front ("some milk" -> "milk", "een pak melk" -> "melk")."""
    text = phonetic.normalize(raw)
    stripped = (FILLERS_NL if lang == "nl" else FILLERS).sub("", text + " ").strip()
    return stripped or text


def _undouble(w: str) -> str:
    return w[:-1] if len(w) > 2 and w[-1] == w[-2] and w[-1] not in "aeiou" else w


def _dutch_singular(word: str) -> str:
    """A crude singular of a Dutch word, the same for both forms: tomaat/tomaten -> tomat, appel/appels -> appel,
    kroket/kroketten -> kroket, druif/druiven -> druif, ui/uien -> ui, broodje/broodjes -> brodje."""
    w = word
    if len(w) >= 4 and w.endswith("en") and (w[-3] not in "aeiouy" or (w[-3] == "i" and w[-4] in "aeiou")):
        # tomaten, kroketten, uien; not citroen (o before the n)
        w = _undouble(w[:-2])
        if w.endswith("v"):
            w = w[:-1] + "f"  # druiven
        elif w.endswith("z"):
            w = w[:-1] + "s"  # kazen
    elif len(w) > 3 and re.search(r"(?:e[lrnm]|je|[^aeiou]e|[^aeiou][aeiouy]|[nt])s$", w):
        w = w[:-1]  # appels, broodjes, courgettes, mango's (normalized: mangos), croissants, champignons
    return re.sub(r"([aeou])\1", r"\1", w)  # tomaat -> tomat, peer -> per, noot -> not


def _dutch_base(word: str) -> str:
    """Also without the diminutive: worstje -> worst, koekjes -> koek, bolletje -> bol."""
    w = _dutch_singular(word)
    for suffix in ("etje", "pje", "tje", "je"):
        if len(w) > len(suffix) + 2 and w.endswith(suffix):
            return _undouble(w[:-len(suffix)])
    return w


def dutch_forms(text: str) -> tuple[str, str]:
    """(singular form, form without diminutive) of a normalized phrase, without spaces."""
    words = text.split()
    return "".join(_dutch_singular(w) for w in words), "".join(_dutch_base(w) for w in words)


@dataclass
class _Entry:
    name: str
    norm: str
    compact: str
    key: tuple[str, ...]
    weight: float
    singular: str = ""
    base: str = ""


class Matcher:
    def __init__(self, vocabulary: list[tuple[str, int]] | list[str], synonyms: dict[str, str] | None = None,
                 translate: bool = True, lang: str = "en"):
        """[vocabulary]: item names (most frequent first) or (name, count) pairs; [synonyms]: spoken -> item;
        [lang]: "en" (English recognizer, Dutch items) or "nl" (Dutch recognizer)."""
        self.lang = "nl" if lang == "nl" else "en"
        pairs = [(v, 1) if isinstance(v, str) else (v[0], int(v[1])) for v in vocabulary]
        top = max([c for _, c in pairs], default=1)
        self.entries: list[_Entry] = []
        self.by_norm: dict[str, str] = {}
        for name, count in pairs:
            norm = phonetic.normalize(name.removesuffix(UNSURE))
            if not norm or norm in self.by_norm:
                continue
            self.by_norm[norm] = name
            self.by_norm.setdefault(norm.replace(" ", ""), name)
            # more frequent items win a tie: up to +0.02
            weight = 0.02 * math.log1p(count) / math.log1p(top) if top > 0 else 0.0
            singular, base = dutch_forms(norm) if self.lang == "nl" else ("", "")
            self.entries.append(_Entry(name, norm, norm.replace(" ", ""), phonetic.dutch_key(norm), weight,
                                       singular, base))
        self.synonyms = {phonetic.normalize(k): v for k, v in (synonyms or {}).items()}
        self.translate = translate and self.lang == "en"

    def __len__(self):
        return len(self.entries)

    def lookup(self, text: str) -> str | None:
        """The item with exactly this name (normalized), if any."""
        norm = phonetic.normalize(text)
        return self.by_norm.get(norm) or self.by_norm.get(norm.replace(" ", ""))

    def match(self, raw: str, boost: set[str] | None = None) -> Match:
        """The best item for transcription [raw]; [boost]: names that get a small bonus (items of the target list)."""
        text = clean(raw, self.lang)
        if not text or not self.entries:
            return Match(None, 0.0, "none")
        exact = self.lookup(text) or self.lookup(phonetic.normalize(raw))
        if exact:
            return Match(exact, 1.0, "exact")
        syn = self.synonyms.get(text) or self.synonyms.get(phonetic.normalize(raw))
        if syn:
            return Match(self.lookup(syn) or syn, 1.0, "synonym")
        if self.translate and text in ENGLISH_DUTCH:
            found = self.lookup(ENGLISH_DUTCH[text])
            if found:
                return Match(found, 0.97, "translation")
        compact = text.replace(" ", "")
        dutch = self.lang == "nl"
        eng = () if dutch else phonetic.english_key(text)
        dut = phonetic.dutch_key(text)
        singular, base = dutch_forms(text) if dutch else ("", "")
        scored: list[tuple[float, str, str]] = []
        for e in self.entries:
            t = difflib.SequenceMatcher(None, compact, e.compact).ratio()
            sd = phonetic.similarity(dut, e.key)
            if dutch:
                # the Dutch recognizer spells Dutch: no English sound rules; word forms instead
                forms = (STEM_SCORE if singular == e.singular else
                         DIMINUTIVE_SCORE if base == e.base else 0.0)
                best, how = max((t, "text"), (sd, "sound-nl"), (forms, "form"))
            else:
                se = phonetic.similarity(eng, e.key)
                best, how = max((t, "text"), (se, "sound-en"), (sd, "sound-nl"))
            # short keys match by chance: a one-syllable miss counts more
            if len(e.key) <= 3 and best < 1.0:
                best -= 0.03
            bonus = e.weight + (0.02 if boost and e.name in boost else 0.0)
            scored.append((best + bonus, e.name, how))
        scored.sort(key=lambda s: -s[0])
        top = scored[0]
        second = scored[1] if len(scored) > 1 else (0.0, None, "")
        m = Match(None, round(top[0], 3), top[2], second[1], round(second[0], 3),
                  [(n, round(s, 3), h) for s, n, h in scored[:5]])
        ahead = top[0] - second[0]
        if (top[0] >= THRESHOLD and ahead >= MARGIN) or (top[0] >= LOW_THRESHOLD and ahead >= LOW_MARGIN):
            m.item = top[1]
        return m
