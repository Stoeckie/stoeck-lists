"""The skill: Alexa requests (already verified) to answers, and the changes on the task lists."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging

from . import files, phonetic
from .config import ListEntry
from .matching import UNSURE, Matcher, clean

log = logging.getLogger("stoeck_lists")

HELP = ("You can say: add hagelslag to Lidl, check off melk on Appie, or: what is on Lidl. "
        "What would you like to do?")
EXAMPLE_LISTS = "For example Lidl or Appie."


def _slot(intent: dict, name: str) -> dict | None:
    slot = (intent.get("slots") or {}).get(name)
    if not slot or not (slot.get("value") or "").strip():
        return None
    return slot


def _resolved(slot: dict | None) -> tuple[str | None, str | None]:
    """(id, name) of the first ER_SUCCESS_MATCH value of [slot], if any."""
    if not slot:
        return None, None
    for authority in ((slot.get("resolutions") or {}).get("resolutionsPerAuthority") or []):
        if (authority.get("status") or {}).get("code") == "ER_SUCCESS_MATCH":
            for v in authority.get("values") or []:
                value = v.get("value") or {}
                if value.get("name"):
                    return value.get("id"), value["name"]
    return None, None


def _join(names: list[str]) -> str:
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:]


class Skill:
    def __init__(self, lists: list[ListEntry], vocabulary: list[tuple[str, int]], task_lists,
                 item_synonyms: dict[str, str] | None = None, log_file: str | None = None,
                 allowed_users: list[str] | None = None, read_max: int = 20, now=None):
        self.task_lists = task_lists
        self.log_file = log_file
        self.allowed_users = set(allowed_users or [])
        self.read_max = read_max
        self._now = now or (lambda: dt.datetime.now(dt.timezone.utc))
        self.item_synonyms = dict(item_synonyms or {})
        self.set_lists(lists)
        self.set_vocabulary(vocabulary)

    def set_lists(self, lists: list[ListEntry]) -> None:
        self.lists = [e for e in lists if not e.readonly]
        self.by_uid = {e.uid: e for e in self.lists}
        self.by_spoken: dict[str, ListEntry] = {}
        for e in self.lists:
            for s in [phonetic.normalize(e.name)] + e.synonyms:
                self.by_spoken.setdefault(s, e)
        self.list_matcher = Matcher(list(self.by_spoken), translate=False)

    def set_vocabulary(self, vocabulary: list[tuple[str, int]]) -> None:
        self.vocabulary = vocabulary
        self.matcher = Matcher(vocabulary, self.item_synonyms)

    # ---- entry point

    def handle(self, envelope: dict) -> dict:
        request = envelope.get("request") or {}
        kind = request.get("type")
        session = envelope.get("session") or {}
        attrs = session.get("attributes") or {}
        user = (((envelope.get("context") or {}).get("System") or {}).get("user") or {}).get("userId") \
            or (session.get("user") or {}).get("userId") or ""
        self._user = hashlib.sha256(user.encode()).hexdigest()[:10] if user else ""
        if self.allowed_users and user not in self.allowed_users:
            self._log({"intent": kind, "result": "user not allowed"})
            return self._say("Sorry, this skill is not set up for your account.")
        if kind == "LaunchRequest":
            return self._say("Family lists. " + HELP, end=False, reprompt=HELP)
        if kind == "SessionEndedRequest":
            return {"version": "1.0", "response": {}}
        if kind != "IntentRequest":
            return self._say("Sorry, I can't do that.")
        intent = request.get("intent") or {}
        name = intent.get("name") or ""
        try:
            return self._intent(name, intent, attrs.get("pending"))
        except Exception:  # noqa: BLE001 - the family hears a short sorry, the details go to the service log
            log.exception("intent %s failed", name)
            self._log({"intent": name, "result": "error"})
            return self._say("Sorry, I could not reach the lists right now. Please try again later.")

    def _intent(self, name: str, intent: dict, pending: dict | None) -> dict:
        item = _slot(intent, "Item")
        lst = _slot(intent, "List")
        if pending and name in ("ListOnly", "ItemOnly", pending.get("intent")):
            # the answer to "Which list?" / "What should I add?": whichever intent Alexa picked for it
            answer_only = name in ("ListOnly", "ItemOnly")
            name = pending["intent"]
            if pending.get("need") == "list":
                if answer_only:
                    lst = lst or ({"value": item["value"]} if item else None)
                    item = pending.get("item")
                else:
                    item = item or pending.get("item")
            elif answer_only:
                item = item or ({"value": lst["value"]} if lst else None)
                lst = pending.get("list")
            else:
                lst = lst or pending.get("list")
        if name == "AddItem":
            return self.add_item(item, lst)
        if name == "CheckItem":
            return self.check_item(item, lst)
        if name == "ReadList":
            return self.read_list(lst)
        if name in ("ListOnly", "ItemOnly"):
            return self._say("Sorry, I didn't get that. " + HELP, end=False, reprompt=HELP)
        if name == "AMAZON.HelpIntent":
            return self._say(HELP, end=False, reprompt=HELP)
        if name in ("AMAZON.StopIntent", "AMAZON.CancelIntent", "AMAZON.NavigateHomeIntent"):
            return self._say("Okay.")
        return self._say("Sorry, I didn't get that. " + HELP, end=False, reprompt=HELP)

    # ---- the lists

    def resolve_list(self, slot: dict | None) -> tuple[ListEntry | None, str]:
        if not slot:
            return None, ""
        raw = slot.get("value") or ""
        uid, name = _resolved(slot)
        if uid in self.by_uid:
            return self.by_uid[uid], raw
        for text in (name, raw):
            if text:
                e = self.by_spoken.get(clean(text)) or self.by_spoken.get(phonetic.normalize(text))
                if e:
                    return e, raw
        m = self.list_matcher.match(raw)
        return (self.by_spoken[m.item] if m.item else None), raw

    def _ask_list(self, intent: str, item: dict | None, why: str = "") -> dict:
        pending = {"intent": intent, "need": "list", "item": {"value": item["value"],
                   "resolutions": item.get("resolutions")} if item else None}
        return self._say(why + "Which list?", end=False, reprompt="Which list? " + EXAMPLE_LISTS,
                         attrs={"pending": pending})

    def _unknown_list(self, intent: str, item: dict | None, raw: str) -> dict:
        return self._ask_list(intent, item, f"I don't know the list {raw}. ")

    # ---- intents

    def add_item(self, item: dict | None, lst: dict | None) -> dict:
        entry, list_raw = self.resolve_list(lst)
        if lst and entry is None:
            return self._unknown_list("AddItem", item, list_raw)
        if entry is None:
            return self._ask_list("AddItem", item)
        if not item:
            return self._say(f"What should I add to {entry.name}?", end=False, reprompt="What should I add?",
                             attrs={"pending": {"intent": "AddItem", "need": "item", "list": {"value": entry.name,
                                    "resolutions": _er_for(entry)}}})
        raw = item["value"]
        tasks = self.task_lists.tasks(entry.uid)
        open_by_norm = {phonetic.normalize(t.title): t for t in tasks if t.open}
        _, canonical = _resolved(item)
        if canonical:
            chosen, score, method = canonical, 1.0, "alexa"
        else:
            in_list = {self.matcher.lookup(t.title) for t in tasks} - {None}
            m = self.matcher.match(raw, boost=in_list)
            chosen, score, method = m.item, m.score, m.method
        unsure = chosen is None
        title = _capital(clean(raw)) + UNSURE if unsure else chosen
        record = {"intent": "AddItem", "list": entry.name, "raw": raw, "item": title, "score": score,
                  "method": method}
        existing = open_by_norm.get(phonetic.normalize(title.removesuffix(UNSURE))) if not unsure \
            else open_by_norm.get(phonetic.normalize(title))
        if existing is not None:
            self._log({**record, "result": "already there"})
            return self._say(f"{existing.title} is already on {entry.name}.")
        self.task_lists.add(entry.uid, title)
        self._log({**record, "result": "added"})
        if unsure:
            return self._say(f"I'm not sure what {clean(raw)} is, so I added it with a question mark to "
                             f"{entry.name}. Please fix it in the app.", card=f"Added {title} to {entry.name}")
        return self._say(f"Added {title} to {entry.name}.")

    def check_item(self, item: dict | None, lst: dict | None) -> dict:
        entry, list_raw = self.resolve_list(lst)
        if lst and entry is None:
            return self._unknown_list("CheckItem", item, list_raw)
        if entry is None:
            if item:
                found = self._find_everywhere(item)
                if found:
                    return self._complete(found[0], found[1], item["value"], 1.0, "exact, list not said")
            return self._ask_list("CheckItem", item)
        if not item:
            return self._say(f"What should I check off on {entry.name}?", end=False,
                             reprompt="What should I check off?",
                             attrs={"pending": {"intent": "CheckItem", "need": "item", "list": {
                                 "value": entry.name, "resolutions": _er_for(entry)}}})
        raw = item["value"]
        open_tasks = self.task_lists.open_tasks(entry.uid)
        if not open_tasks:
            self._log({"intent": "CheckItem", "list": entry.name, "raw": raw, "result": "list empty"})
            return self._say(f"{entry.name} is empty.")
        by_norm = {}
        for t in open_tasks:
            by_norm.setdefault(phonetic.normalize(t.title), t)
            by_norm.setdefault(phonetic.normalize(t.title.removesuffix(UNSURE)), t)
        _, canonical = _resolved(item)
        task = by_norm.get(phonetic.normalize(canonical)) if canonical else None
        score, method = (1.0, "alexa") if task else (0.0, "")
        if task is None:
            m = Matcher([t.title for t in open_tasks], self._open_synonyms(open_tasks)).match(raw)
            if m.item:
                task, score, method = next(t for t in open_tasks if t.title == m.item), m.score, m.method
            else:
                score, method = m.score, m.method
        if task is None:
            self._log({"intent": "CheckItem", "list": entry.name, "raw": raw, "item": canonical, "score": score,
                       "method": method, "result": "not found"})
            return self._say(f"I could not find {canonical or clean(raw)} on {entry.name}.")
        return self._complete(entry, task, raw, score, method)

    def _open_synonyms(self, open_tasks) -> dict[str, str]:
        """Spoken forms (config) and English words of items that are open in the list."""
        titles = {phonetic.normalize(t.title): t.title for t in open_tasks}
        return {k: titles[phonetic.normalize(v)] for k, v in self.item_synonyms.items()
                if phonetic.normalize(v) in titles}

    def _find_everywhere(self, item: dict):
        """(list, task) when the item is open on exactly one list, said exactly (or resolved by Alexa)."""
        _, canonical = _resolved(item)
        wanted = {phonetic.normalize(x) for x in (canonical, clean(item["value"])) if x}
        hits = []
        for e in self.lists:
            for t in self.task_lists.open_tasks(e.uid):
                if phonetic.normalize(t.title) in wanted:
                    hits.append((e, t))
                    break
        return hits[0] if len(hits) == 1 else None

    def _complete(self, entry: ListEntry, task, raw: str, score: float, method: str) -> dict:
        record = {"intent": "CheckItem", "list": entry.name, "raw": raw, "item": task.title, "score": score,
                  "method": method}
        if task.view.recurring:
            self._log({**record, "result": "recurring, not changed"})
            return self._say(f"{task.title} repeats. Please check it off in the app.")
        self.task_lists.complete(entry.uid, task)
        self._log({**record, "result": "completed"})
        return self._say(f"Checked off {task.title} on {entry.name}.")

    def read_list(self, lst: dict | None) -> dict:
        entry, list_raw = self.resolve_list(lst)
        if lst and entry is None:
            return self._unknown_list("ReadList", None, list_raw)
        if entry is None:
            return self._ask_list("ReadList", None)
        titles = [t.title for t in self.task_lists.open_tasks(entry.uid)]
        self._log({"intent": "ReadList", "list": entry.name, "raw": list_raw, "result": f"{len(titles)} open"})
        if not titles:
            return self._say(f"{entry.name} is empty.")
        said = titles[:self.read_max]
        more = len(titles) - len(said)
        text = f"{entry.name} has {len(titles)} item{'s' if len(titles) != 1 else ''}: "
        text += _join(said) + (f", and {more} more." if more else ".")
        return self._say(text, card=f"{entry.name}:\n" + "\n".join(titles))

    # ---- helpers

    def _say(self, text: str, end: bool = True, reprompt: str | None = None, attrs: dict | None = None,
             card: str | None = None) -> dict:
        response: dict = {"outputSpeech": {"type": "PlainText", "text": text}, "shouldEndSession": end}
        if reprompt and not end:
            response["reprompt"] = {"outputSpeech": {"type": "PlainText", "text": reprompt}}
        if card:
            response["card"] = {"type": "Simple", "title": "Family lists", "content": card}
        return {"version": "1.0", "sessionAttributes": attrs or {}, "response": response}

    def _log(self, record: dict) -> None:
        record = {"time": self._now().astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                  **record, "user": getattr(self, "_user", "")}
        if self.log_file:
            try:
                files.append_private(self.log_file, json.dumps(record, ensure_ascii=False))
            except OSError:
                log.exception("cannot write the action log")


def _er_for(entry: ListEntry) -> dict:
    """A resolution as Alexa sends it, so that a pending list is found again by its uid."""
    return {"resolutionsPerAuthority": [{"status": {"code": "ER_SUCCESS_MATCH"},
                                         "values": [{"value": {"id": entry.uid, "name": entry.name}}]}]}
