"""Which Dutch item did the English speech recognizer mean?

Candidates are scored on three things and the best of them counts:
- the text itself (normalized, also without spaces: "pinda kaas" = "Pindakaas"),
- the sound: the transcription read as English against the item read as Dutch (see phonetic.py), and the
  transcription read as Dutch too (a recognizer that wrote "brood" spells it the Dutch way),
- a small English-Dutch word list for groceries said in English ("cheese" -> Kaas), only for items in the vocabulary.
A best candidate is taken when its score is high enough and clearly ahead of the next one; otherwise the caller adds
the transcription itself, marked with " (?)".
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


def clean(raw: str) -> str:
    """The transcription without filler words in front ("some milk" -> "milk")."""
    text = phonetic.normalize(raw)
    stripped = FILLERS.sub("", text + " ").strip()
    return stripped or text


@dataclass
class _Entry:
    name: str
    norm: str
    compact: str
    key: tuple[str, ...]
    weight: float


class Matcher:
    def __init__(self, vocabulary: list[tuple[str, int]] | list[str], synonyms: dict[str, str] | None = None,
                 translate: bool = True):
        """[vocabulary]: item names (most frequent first) or (name, count) pairs; [synonyms]: spoken -> item."""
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
            self.entries.append(_Entry(name, norm, norm.replace(" ", ""), phonetic.dutch_key(norm), weight))
        self.synonyms = {phonetic.normalize(k): v for k, v in (synonyms or {}).items()}
        self.translate = translate

    def __len__(self):
        return len(self.entries)

    def lookup(self, text: str) -> str | None:
        """The item with exactly this name (normalized), if any."""
        norm = phonetic.normalize(text)
        return self.by_norm.get(norm) or self.by_norm.get(norm.replace(" ", ""))

    def match(self, raw: str, boost: set[str] | None = None) -> Match:
        """The best item for transcription [raw]; [boost]: names that get a small bonus (items of the target list)."""
        text = clean(raw)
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
        eng = phonetic.english_key(text)
        dut = phonetic.dutch_key(text)
        scored: list[tuple[float, str, str]] = []
        for e in self.entries:
            t = difflib.SequenceMatcher(None, compact, e.compact).ratio()
            se = phonetic.similarity(eng, e.key)
            sd = phonetic.similarity(dut, e.key)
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
