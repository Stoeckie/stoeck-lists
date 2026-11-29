"""Sound keys for matching what the English speech recognizer wrote down against Dutch words.

Alexa only has English models here, so "hagelslag" comes back as "hug a slack" and "kaas" as "cause". Both sides are
turned into the same small set of sounds, each with the spelling rules of its own language:

    Dutch    g, ch -> X (the guttural "gh")   oe -> U ("oo")   ij, ei -> AI ("ay"/"eye")   ui -> UI   eu -> EU
             sch -> S X   aa -> A   ee -> EE   ie -> I   uu, u -> Y   -tje -> TJ @   -je -> J @   final d -> T
    English  oo -> U   ee, ea -> I   ay, ai -> EE   au, aw -> O   ow, ou -> AU   ch -> TJ   sh -> SH   c -> K/S
             silent final e, magic e (lime -> L AI M), u in a closed syllable -> A ("hug")

and compared with an edit distance whose costs know which sounds an English ear confuses (G/X/H/K, T/D, F/V/W,
S/Z, vowels with each other, a lost schwa or h is cheap). No dependencies.
"""

from __future__ import annotations

import re
import unicodedata

VOWELS = {"A", "E", "EE", "I", "O", "U", "Y", "@", "AI", "AU", "UI", "EU", "OI"}

_PAIRS = {
    # vowels
    ("A", "O"): 0.25, ("A", "E"): 0.3, ("A", "@"): 0.25, ("A", "AU"): 0.35, ("E", "I"): 0.3, ("E", "EE"): 0.2,
    ("E", "@"): 0.15, ("EE", "AI"): 0.2, ("EE", "I"): 0.25, ("I", "Y"): 0.3, ("I", "AI"): 0.3, ("U", "Y"): 0.25,
    ("U", "O"): 0.25, ("O", "AU"): 0.3, ("O", "OI"): 0.3, ("AU", "UI"): 0.2, ("UI", "OI"): 0.25, ("UI", "AI"): 0.3,
    ("UI", "Y"): 0.35, ("EU", "@"): 0.2, ("EU", "Y"): 0.25, ("EU", "E"): 0.3, ("Y", "@"): 0.3, ("Y", "A"): 0.35,
    ("I", "@"): 0.3, ("O", "@"): 0.3, ("U", "@"): 0.3, ("U", "AU"): 0.35, ("A", "AI"): 0.35,
    # consonants
    ("P", "B"): 0.2, ("T", "D"): 0.15, ("K", "G"): 0.25, ("G", "X"): 0.2, ("X", "H"): 0.25, ("K", "X"): 0.3,
    ("G", "H"): 0.3, ("F", "V"): 0.15, ("V", "W"): 0.25, ("F", "W"): 0.4, ("S", "Z"): 0.15, ("S", "SH"): 0.3,
    ("SH", "TJ"): 0.3, ("TJ", "DJ"): 0.2, ("DJ", "J"): 0.4, ("SH", "J"): 0.5, ("TJ", "T"): 0.5, ("L", "R"): 0.6,
    ("M", "N"): 0.4, ("N", "NG"): 0.3, ("Z", "SH"): 0.35, ("K", "T"): 0.8, ("P", "T"): 0.8, ("B", "W"): 0.6,
    ("B", "V"): 0.5, ("X", "SH"): 0.6, ("D", "J"): 0.7, ("W", "U"): 0.5, ("J", "I"): 0.4,
}
SUB = {**_PAIRS, **{(b, a): c for (a, b), c in _PAIRS.items()}}
INDEL = {"@": 0.25, "H": 0.35, "R": 0.5, "J": 0.5, "W": 0.6, "T": 0.8, "D": 0.8}  # vowels: 0.45, others 1


def strip_accents(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def normalize(text: str) -> str:
    """Lower case, no accents, only letters, digits and single spaces."""
    text = strip_accents(text).lower().replace("&", " en ").replace("'", "")
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def _apply(word: str, rules: list[tuple[str, tuple[str, ...]]]) -> list[str]:
    out: list[str] = []
    i = 0
    while i < len(word):
        for pattern, tokens in rules:
            if word.startswith(pattern, i):
                out.extend(tokens)
                i += len(pattern)
                break
        else:
            c = word[i]
            if c.isalpha():
                out.append(c.upper())
            i += 1
    return out


def _collapse(tokens: list[str]) -> list[str]:
    out: list[str] = []
    for t in tokens:
        if out and out[-1] == t and t not in VOWELS:
            continue
        out.append(t)
    return out


_DUTCH = sorted([
    ("sch", ("S", "X")), ("ch", ("X",)), ("gh", ("G",)), ("ng", ("NG",)), ("nk", ("NG", "K")), ("ck", ("K",)),
    ("th", ("T",)), ("ph", ("F",)), ("qu", ("K", "W")), ("x", ("K", "S")), ("tj", ("TJ",)), ("sj", ("SH",)),
    ("dj", ("DJ",)), ("aai", ("AI",)), ("ooi", ("OI",)), ("oei", ("U", "I")), ("ieuw", ("I", "U")),
    ("ieu", ("I", "U")), ("eeuw", ("EE", "W")), ("aa", ("A",)), ("ee", ("EE",)), ("oo", ("O",)), ("uu", ("Y",)),
    ("oe", ("U",)), ("ie", ("I",)), ("eu", ("EU",)), ("ui", ("UI",)), ("ij", ("AI",)), ("ei", ("AI",)),
    ("ey", ("AI",)), ("ou", ("AU",)), ("au", ("AU",)), ("a", ("A",)), ("e", ("E",)), ("i", ("I",)), ("o", ("O",)),
    ("u", ("Y",)), ("y", ("I",)), ("g", ("X",)), ("j", ("J",)), ("v", ("V",)), ("w", ("W",)), ("z", ("Z",)),
    ("c", ("K",)), ("ç", ("S",)),
], key=lambda r: -len(r[0]))


def dutch_word(word: str) -> list[str]:
    w = word
    if not w:
        return []
    if w.isdigit():
        return list(w)
    # c before e/i sounds as s
    w = re.sub(r"c(?=[eiy])", "s", w)
    # d at the end of a syllable sounds as t (broodje, goedkoop)
    w = re.sub(r"d(?=[^aeiouyrlw])", "t", w)
    # an initial y before a vowel is a consonant (yoghurt)
    w = re.sub(r"^y(?=[aeou])", "j", w)
    ending: list[str] = []
    m = re.search(r"(tje|je|isch|e|en|el|er|es|et|em)$", w)
    if m and len(w) > len(m.group(1)) + 1 and m.group(1) not in ("isch",) and not re.search(r"(ee|ie|oe)$", w):
        tail = m.group(1)
        if tail == "tje":
            ending, w = ["TJ", "@"], w[:-3]
        elif tail == "je" and w[-3] not in "aeiou":
            ending, w = ["J", "@"], w[:-2]
        elif tail == "e" and w[-2] not in "aeiou":
            ending, w = ["@"], w[:-1]
        elif len(tail) == 2 and tail[0] == "e" and w[-3] not in "aeiou":
            ending, w = ["@", tail[1].upper()], w[:-2]
    elif m and m.group(1) == "isch":
        ending, w = ["I", "S"], w[:-4]
    # unstressed prefixes
    pre: list[str] = []
    pm = re.match(r"(ge|be|ver)(?=[^aeiou])", w)
    if pm and len(w) > len(pm.group(1)) + 3:
        pre = {"ge": ["X", "@"], "be": ["B", "@"], "ver": ["V", "@", "R"]}[pm.group(1)]
        w = w[len(pm.group(1)):]
    tokens = _apply(w, _DUTCH)
    if not ending and tokens and tokens[-1] == "D":
        tokens[-1] = "T"
    if not ending and tokens and tokens[-1] == "B":
        tokens[-1] = "P"
    return pre + tokens + ending


_ENGLISH = sorted([
    ("tion", ("SH", "@", "N")), ("sion", ("SH", "@", "N")), ("tch", ("TJ",)), ("sch", ("S", "K")), ("sh", ("SH",)),
    ("ch", ("TJ",)), ("th", ("T",)), ("ph", ("F",)), ("ck", ("K",)), ("wh", ("W",)), ("qu", ("K", "W")),
    ("x", ("K", "S")), ("dge", ("DJ",)), ("dg", ("DJ",)), ("ng", ("NG",)), ("nk", ("NG", "K")), ("igh", ("AI",)),
    ("oo", ("U",)), ("ee", ("I",)), ("ea", ("I",)), ("ie", ("I",)), ("ai", ("EE",)), ("ay", ("EE",)),
    ("ei", ("EE",)), ("ey", ("EE",)), ("oa", ("O",)), ("ow", ("AU",)), ("ou", ("AU",)), ("au", ("O",)),
    ("aw", ("O",)), ("oi", ("OI",)), ("oy", ("OI",)), ("ue", ("U",)), ("ew", ("U",)), ("ur", ("EU", "R")),
    ("ir", ("EU", "R")), ("a", ("A",)), ("e", ("E",)), ("i", ("I",)), ("o", ("O",)), ("u", ("U",)),
    ("y", ("I",)), ("j", ("DJ",)), ("g", ("G",)), ("c", ("K",)), ("v", ("V",)), ("w", ("W",)), ("z", ("Z",)),
], key=lambda r: -len(r[0]))

_LONG = {"a": "EE", "e": "I", "i": "AI", "o": "O", "u": "U", "y": "AI"}


def english_word(word: str) -> list[str]:
    w = word
    if not w:
        return []
    if w.isdigit():
        return list(w)
    if w == "a":
        return ["@"]
    if w in ("i", "eye", "aye"):
        return ["AI"]
    w = re.sub(r"^kn", "n", w)
    w = re.sub(r"^wr", "r", w)
    w = re.sub(r"^ps", "s", w)
    w = re.sub(r"(?<=[aeiou])gh(?![aeiou])", "", w)  # night, though
    w = re.sub(r"c(?=[eiy])", "s", w)
    w = re.sub(r"^y(?=[aeiou])", "J", w)
    ending: list[str] = []
    if len(w) > 2 and w.endswith("le") and w[-3] not in "aeiou":
        ending, w = ["@", "L"], w[:-2]
    elif len(w) > 2 and w.endswith("er"):
        ending, w = ["@", "R"], w[:-2]
    elif len(w) > 3 and w.endswith("e") and w[-2] not in "aeiouy":
        # silent final e; a single vowel before the single consonant is long ("lime", "cake")
        m = re.search(r"(?:^|[^aeiou])([aeiouy])([^aeiouy])e$", w)
        if m:
            w = w[:m.start(1)] + "\x00" + m.group(1) + w[m.end(1):-1]
        else:
            w = w[:-1]
    elif len(w) > 1 and w.endswith("y") and w[-2] not in "aeiou":
        ending, w = (["AI"] if len(w) <= 3 else ["I"]), w[:-1]
    elif len(w) > 1 and w.endswith("a") and w[-2] not in "aeiou":
        ending, w = ["@"], w[:-1]
    tokens: list[str] = []
    i = 0
    while i < len(w):
        if w[i] == "\x00":
            tokens.append(_LONG[w[i + 1]])
            i += 2
            continue
        if w[i] == "J":
            tokens.append("J")
            i += 1
            continue
        if w[i] == "u" and (i + 1 < len(w)) and w[i + 1] not in "aeiouy" and (
                i + 2 >= len(w) or w[i + 2] not in "aeiouy" or w[i + 1] == w[i + 2]):
            tokens.append("A")  # hug, slug, butter
            i += 1
            continue
        for pattern, toks in _ENGLISH:
            if w.startswith(pattern, i):
                tokens.extend(toks)
                i += len(pattern)
                break
        else:
            if w[i].isalpha():
                tokens.append(w[i].upper())
            i += 1
    return tokens + ending


def dutch_key(text: str) -> tuple[str, ...]:
    return tuple(_collapse([t for word in normalize(text).split() for t in dutch_word(word)]))


def english_key(text: str) -> tuple[str, ...]:
    return tuple(_collapse([t for word in normalize(text).split() for t in english_word(word)]))


def _sub(a: str, b: str) -> float:
    if a == b:
        return 0.0
    c = SUB.get((a, b))
    if c is not None:
        return c
    if a in VOWELS and b in VOWELS:
        return 0.45
    return 1.0


def _indel(t: str) -> float:
    if t in INDEL:
        return INDEL[t]
    return 0.45 if t in VOWELS else 1.0


def distance(a: tuple[str, ...], b: tuple[str, ...]) -> float:
    """Weighted edit distance of two sound keys."""
    prev = [0.0]
    for t in b:
        prev.append(prev[-1] + _indel(t))
    for x in a:
        cur = [prev[0] + _indel(x)]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + _indel(x), cur[j - 1] + _indel(y), prev[j - 1] + _sub(x, y)))
        prev = cur
    return prev[-1]


def similarity(a: tuple[str, ...], b: tuple[str, ...]) -> float:
    """1 for the same sounds, 0 for nothing in common."""
    if not a or not b:
        return 0.0
    size = max(sum(_weight(t) for t in a), sum(_weight(t) for t in b))
    return max(0.0, 1.0 - distance(a, b) / size)


def _weight(t: str) -> float:
    return 0.6 if t in VOWELS else 1.0
