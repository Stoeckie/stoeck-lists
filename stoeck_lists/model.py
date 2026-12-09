"""The Alexa interaction model (paste into the developer console's JSON editor, once per locale).

en-GB and en-US get the same English model (Sync Locales in the console copies en-GB to en-US anyway); nl-NL gets
Dutch samples and invocation name, with the same intents and slot types, so the backend handles both alike.
"""

from __future__ import annotations

import hashlib
import re

from . import phonetic
from .config import ListEntry
from .matching import ENGLISH_DUTCH, UNSURE

INVOCATION = "home task"  # chosen 9-12-2026: singular; "family lists" was misheard as "family list"
# Alexa allows one-word invocation names only for a brand the developer owns (and compounds only in German skills),
# so not "gezinslijsten"; two words, no article or preposition.
INVOCATION_NL = "onze lijsten"
INVOCATIONS = {"en-GB": INVOCATION, "en-US": INVOCATION, "nl-NL": INVOCATION_NL}
LOCALES = ("en-GB", "en-US", "nl-NL")
MAX_ITEMS = 9000  # Alexa: 50,000 values (with synonyms) per catalog; this keeps the model small
_BAD = re.compile(r"[^\w\s'.,&+\-/]")

SAMPLES_EN = {
    "AddItem": [
        "add {Item} to {List}", "add {Item} to the {List} list", "add {Item} to {List} list",
        "add {Item} to my {List} list", "add {Item} on {List}", "put {Item} on {List}",
        "put {Item} on the {List} list", "put {Item} on {List} list", "{Item} on {List}", "{Item} to {List}",
        "to add {Item} to {List}", "to put {Item} on {List}", "to add {Item} to the {List} list",
        "add {Item}", "add {Item} to the list", "put {Item} on the list", "we need {Item}",
        "we need {Item} from {List}", "we are out of {Item}",
    ],
    "CheckItem": [
        "check off {Item} on {List}", "check off {Item} from {List}", "check {Item} off {List}",
        "check {Item} off the {List} list", "tick off {Item} from {List}", "tick off {Item} on {List}",
        "tick {Item} off {List}", "remove {Item} from {List}", "remove {Item} from the {List} list",
        "cross off {Item} on {List}", "cross {Item} off {List}", "to check off {Item} on {List}",
        "to remove {Item} from {List}", "to tick off {Item} from {List}", "I bought {Item}",
        "I bought {Item} at {List}", "I got {Item}", "I've got {Item}", "check off {Item}", "tick off {Item}",
        "remove {Item}", "mark {Item} as done on {List}", "{Item} is done on {List}",
    ],
    "ReadList": [
        "what is on {List}", "what's on {List}", "what is on the {List} list", "what's on the {List} list",
        "what is on my {List} list", "read {List}", "read the {List} list", "read {List} list", "read out {List}",
        "read out the {List} list", "what do we need from {List}", "what do I need at {List}", "to read {List}",
        "to read the {List} list", "what is on the list", "read the list",
    ],
    "ListOnly": [
        "{List}", "the {List} list", "{List} list", "to {List}", "on {List}", "to the {List} list",
        "on the {List} list", "from {List}", "at {List}", "the {List}",
    ],
    "ItemOnly": ["{Item}", "some {Item}"],
}
SAMPLES_NL = {
    "AddItem": [
        "zet {Item} op {List}", "zet {Item} op de {List} lijst", "zet {Item} op de {List}",
        "zet {Item} op mijn {List} lijst", "zet {Item} op de lijst van {List}", "voeg {Item} toe aan {List}",
        "voeg {Item} toe aan de {List} lijst", "voeg {Item} toe aan de {List}", "{Item} op {List}",
        "{Item} op de {List} lijst", "{Item} op de {List}", "{Item} toevoegen aan {List}",
        "schrijf {Item} op {List}", "om {Item} op {List} te zetten", "om {Item} toe te voegen aan {List}",
        "zet {Item} op de lijst", "zet {Item} erop", "voeg {Item} toe", "schrijf {Item} op",
        "we hebben {Item} nodig", "we hebben {Item} nodig van {List}", "{Item} is op",
    ],
    "CheckItem": [
        "vink {Item} af op {List}", "vink {Item} af op de {List} lijst", "vink {Item} af op de {List}",
        "{Item} afvinken op {List}", "{Item} is gekocht", "{Item} is gekocht bij {List}",
        "{Item} is gekocht bij de {List}", "ik heb {Item} gekocht", "ik heb {Item} gekocht bij {List}",
        "ik heb {Item} gekocht bij de {List}", "haal {Item} van {List}", "haal {Item} van de {List} lijst",
        "haal {Item} van de {List}", "haal {Item} van de lijst", "streep {Item} af", "streep {Item} af op {List}",
        "verwijder {Item} van {List}", "om {Item} af te vinken op {List}", "vink {Item} af",
        "{Item} is klaar op {List}",
    ],
    "ReadList": [
        "wat staat er op {List}", "wat staat er op de {List} lijst", "wat staat er op de {List}",
        "wat staat er op mijn {List} lijst", "wat staat op {List}", "lees {List} voor", "lees de {List} lijst voor",
        "lees de {List} voor", "lees {List}", "wat moeten we halen bij {List}", "wat moet ik halen bij de {List}",
        "wat hebben we nodig van {List}", "wat er op {List} staat", "wat er op de {List} lijst staat",
        "om {List} voor te lezen", "wat staat er op de lijst", "lees de lijst voor",
    ],
    "ListOnly": [
        "{List}", "de {List}", "de {List} lijst", "{List} lijst", "op {List}", "op de {List}", "op de {List} lijst",
        "naar {List}", "bij {List}", "bij de {List}", "van {List}", "van de {List}", "aan {List}",
    ],
    "ItemOnly": ["{Item}", "wat {Item}", "een {Item}"],
}
SAMPLES = {"en-GB": SAMPLES_EN, "en-US": SAMPLES_EN, "nl-NL": SAMPLES_NL}
SLOTS = {"AddItem": ["Item", "List"], "CheckItem": ["Item", "List"], "ReadList": ["List"], "ListOnly": ["List"],
         "ItemOnly": ["Item"]}
SLOT_TYPES = {"Item": "LIST_ITEM", "List": "LIST_NAME"}
BUILT_IN = ["AMAZON.CancelIntent", "AMAZON.HelpIntent", "AMAZON.StopIntent", "AMAZON.NavigateHomeIntent",
            "AMAZON.FallbackIntent", "AMAZON.YesIntent", "AMAZON.NoIntent"]


def _spoken(text: str) -> str:
    return " ".join(text.split())


def list_values(lists: list[ListEntry]) -> list[dict]:
    out = []
    for e in lists:
        if e.readonly:
            continue
        name = _spoken(e.name)
        syns = [s for s in e.synonyms if s != phonetic.normalize(name)]
        value = {"id": e.uid, "name": {"value": name}}
        if syns:
            value["name"]["synonyms"] = syns
        out.append(value)
    return out


# Alexa refuses an empty custom slot type; a fresh account with no tasks gets these.
SEED_ITEMS_EN = [("milk", 0), ("bread", 0), ("cheese", 0)]
SEED_ITEMS_NL = [("melk", 0), ("brood", 0), ("kaas", 0)]


def item_values(vocabulary: list[tuple[str, int]], item_synonyms: dict[str, str], limit: int = MAX_ITEMS,
                english: bool = True) -> list[dict]:
    """The LIST_ITEM values; [english]: with the English grocery words as synonyms (not for nl-NL)."""
    values: list[dict] = []
    taken: set[str] = set()
    by_norm: dict[str, dict] = {}
    for name, _count in vocabulary:
        name = _spoken(name)
        norm = phonetic.normalize(name)
        if not norm or name.endswith(UNSURE) or len(name) > 140 or _BAD.search(name) or norm in taken:
            continue
        taken.add(norm)
        value = {"id": "i" + hashlib.sha256(norm.encode()).hexdigest()[:12], "name": {"value": name}}
        by_norm[norm] = value
        values.append(value)
        if len(values) >= limit:
            break
    extra = [(phonetic.normalize(k), phonetic.normalize(v)) for k, v in item_synonyms.items()]
    if english:
        extra += [(k, phonetic.normalize(v)) for k, v in ENGLISH_DUTCH.items()]
    for spoken, target in extra:
        value = by_norm.get(target) or by_norm.get(target.replace(" ", ""))
        if value is None or not spoken or spoken in taken:
            continue
        taken.add(spoken)
        value["name"].setdefault("synonyms", []).append(spoken)
    return values


def interaction_model(lists: list[ListEntry], vocabulary: list[tuple[str, int]], item_synonyms: dict[str, str],
                      limit: int = MAX_ITEMS, locale: str = "en-GB") -> dict:
    samples_by_intent = SAMPLES[locale]
    intents = [{"name": n, "samples": []} for n in BUILT_IN]
    for name, samples in samples_by_intent.items():
        intents.append({"name": name, "slots": [{"name": s, "type": SLOT_TYPES[s]} for s in SLOTS[name]],
                        "samples": samples})
    return {"interactionModel": {"languageModel": {
        "invocationName": INVOCATIONS[locale],
        "intents": intents,
        "types": [{"name": "LIST_NAME", "values": list_values(lists)},
                  {"name": "LIST_ITEM", "values": item_values(vocabulary, item_synonyms, limit,
                                                              english=not locale.startswith("nl"))
                   or item_values(SEED_ITEMS_NL if locale.startswith("nl") else SEED_ITEMS_EN, {}, limit,
                                  english=False)}],
    }}}


# ---- Alexa's rules for a model (what the console's build and certification check), see check()

FORBIDDEN_IN_INVOCATION = {"alexa", "amazon", "echo", "skill", "app", "computer", "ziggy"}
LAUNCH_WORDS = {
    "en": {"ask", "begin", "launch", "load", "open", "play", "resume", "run", "start", "talk", "tell", "use",
           "and", "with", "to", "from", "in", "using", "about", "by", "for", "if", "whether"},
    "nl": {"open", "start", "begin", "speel", "vraag", "vertel", "zeg", "gebruik", "laad", "lanceer", "activeer",
           "en", "met", "naar", "van", "in", "over", "om", "voor", "of", "dat", "bij", "aan", "op"},
}
ARTICLES = {"en": {"the", "a", "an"}, "nl": {"de", "het", "een"}}
MAX_SAMPLE = 200  # characters
MAX_VALUE = 140


def check(model: dict, locale: str) -> list[str]:
    """Problems with [model] by Alexa's rules: invocation name, samples, slots, slot values. Empty when fine."""
    lang = "nl" if locale.startswith("nl") else "en"
    lm = model["interactionModel"]["languageModel"]
    out: list[str] = []
    for t in lm.get("types", []):
        if not t.get("values"):
            out.append(f"slot type {t['name']} is empty")
    inv = lm["invocationName"]
    words = inv.split()
    if not re.fullmatch(r"[a-z][a-z' ]*[a-z]", inv) or "  " in inv:
        out.append(f"invocation name {inv!r}: only lower case letters, single spaces, apostrophes")
    if not 2 <= len(inv) <= 50:
        out.append(f"invocation name {inv!r}: 2 to 50 characters")
    if len(words) < 2:
        out.append(f"invocation name {inv!r}: one word is only allowed for an owned brand")
    if set(words) & FORBIDDEN_IN_INVOCATION:
        out.append(f"invocation name {inv!r}: contains a wake word or 'skill'/'app'")
    if set(words) & LAUNCH_WORDS[lang]:
        out.append(f"invocation name {inv!r}: contains a launch phrase or connecting word")
    if len(words) == 2 and (words[0] in ARTICLES[lang] or words[0] in LAUNCH_WORDS[lang]):
        out.append(f"invocation name {inv!r}: two words starting with an article or preposition")
    types = {t["name"]: t for t in lm.get("types", [])}
    seen: dict[str, str] = {}
    for intent in lm["intents"]:
        name = intent["name"]
        slots = {s["name"] for s in intent.get("slots", [])}
        for slot in intent.get("slots", []):
            if slot["type"] not in types and not slot["type"].startswith("AMAZON."):
                out.append(f"{name}: slot type {slot['type']} not defined")
        if not name.startswith("AMAZON.") and not intent.get("samples"):
            out.append(f"{name}: custom intent without samples")
        used: set[str] = set()
        for sample in intent.get("samples", []):
            key = " ".join(sample.lower().split())
            if key in seen:
                out.append(f"{name}: sample {sample!r} also in {seen[key]}")
            seen[key] = name
            if len(sample) > MAX_SAMPLE:
                out.append(f"{name}: sample {sample!r} longer than {MAX_SAMPLE} characters")
            if re.search(r"[0-9!?,;:\"()\[\]<>]", re.sub(r"\{\w+\}", "", sample)):
                out.append(f"{name}: sample {sample!r}: digits or punctuation")
            if sample != sample.strip() or "  " in sample:
                out.append(f"{name}: sample {sample!r}: extra spaces")
            if re.search(r"\}\s*\{", sample):
                out.append(f"{name}: sample {sample!r}: two slots next to each other")
            if re.search(r"\w\{|\}\w", sample):
                out.append(f"{name}: sample {sample!r}: slot not separated by a space")
            if inv in key:
                out.append(f"{name}: sample {sample!r} contains the invocation name")
            referenced = re.findall(r"\{(\w+)\}", sample)
            if not set(referenced) <= slots:
                out.append(f"{name}: sample {sample!r}: undeclared slot")
            if len(referenced) != len(set(referenced)):
                out.append(f"{name}: sample {sample!r}: a slot twice")
            used |= set(referenced)
        if slots - used and intent.get("samples"):
            out.append(f"{name}: slots {sorted(slots - used)} in no sample")
    for t in types.values():
        ids: set[str] = set()
        spoken: set[str] = set()
        for v in t["values"]:
            if v.get("id") in ids:
                out.append(f"{t['name']}: id {v.get('id')} twice")
            ids.add(v.get("id"))
            for s in [v["name"]["value"]] + v["name"].get("synonyms", []):
                if not s.strip() or len(s) > MAX_VALUE:
                    out.append(f"{t['name']}: value {s!r} empty or longer than {MAX_VALUE}")
                k = s.lower()
                if k in spoken:
                    out.append(f"{t['name']}: {s!r} leads to two values")
                spoken.add(k)
    return out
