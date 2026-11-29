"""The Alexa interaction model (paste into the developer console's JSON editor, once per locale)."""

from __future__ import annotations

import hashlib
import re

from . import phonetic
from .config import ListEntry
from .matching import ENGLISH_DUTCH, UNSURE

INVOCATION = "family lists"
LOCALES = ("en-GB", "en-US")
MAX_ITEMS = 9000  # Alexa: 50,000 values (with synonyms) per catalog; this keeps the model small
_BAD = re.compile(r"[^\w\s'.,&+\-/]")

SAMPLES = {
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
SLOTS = {"AddItem": ["Item", "List"], "CheckItem": ["Item", "List"], "ReadList": ["List"], "ListOnly": ["List"],
         "ItemOnly": ["Item"]}
SLOT_TYPES = {"Item": "LIST_ITEM", "List": "LIST_NAME"}
BUILT_IN = ["AMAZON.CancelIntent", "AMAZON.HelpIntent", "AMAZON.StopIntent", "AMAZON.NavigateHomeIntent",
            "AMAZON.FallbackIntent"]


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


def item_values(vocabulary: list[tuple[str, int]], item_synonyms: dict[str, str], limit: int = MAX_ITEMS) -> list[dict]:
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
    extra += [(k, phonetic.normalize(v)) for k, v in ENGLISH_DUTCH.items()]
    for spoken, target in extra:
        value = by_norm.get(target) or by_norm.get(target.replace(" ", ""))
        if value is None or not spoken or spoken in taken:
            continue
        taken.add(spoken)
        value["name"].setdefault("synonyms", []).append(spoken)
    return values


def interaction_model(lists: list[ListEntry], vocabulary: list[tuple[str, int]], item_synonyms: dict[str, str],
                      limit: int = MAX_ITEMS) -> dict:
    intents = [{"name": n, "samples": []} for n in BUILT_IN]
    for name, samples in SAMPLES.items():
        intents.append({"name": name, "slots": [{"name": s, "type": SLOT_TYPES[s]} for s in SLOTS[name]],
                        "samples": samples})
    return {"interactionModel": {"languageModel": {
        "invocationName": INVOCATION,
        "intents": intents,
        "types": [{"name": "LIST_NAME", "values": list_values(lists)},
                  {"name": "LIST_ITEM", "values": item_values(vocabulary, item_synonyms, limit)}],
    }}}
