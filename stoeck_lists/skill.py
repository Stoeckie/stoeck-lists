"""The skill: Alexa requests (already verified) to answers, and the changes on the task lists."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import os
import logging

from . import files, phonetic
from .config import ListEntry
from .matching import UNSURE, Matcher, clean

log = logging.getLogger("stoeck_lists")

# The answers per language: "en" for en-GB/en-US, "nl" for nl-NL (the request's locale decides).
TEXTS = {
    "en": {
        "help": "You can say: add hagelslag to Lidl, check off melk on Appie, or: what is on Lidl. "
                "What would you like to do?",
        "launch": "How can I help?",
        "not_allowed": "Sorry, this skill is not set up for your account.",
        "cannot": "Sorry, I can't do that.",
        "error": "Sorry, I could not reach the lists right now. Please try again later.",
        "not_understood": "Sorry, I didn't get that. ",
        "bye": "Okay.",
        "which_list": "Which list?",
        "which_list_reprompt": "Which list? For example Lidl or Appie.",
        "unknown_list": "I don't know the list {raw}. ",
        "what_add": "What should I add to {list}?",
        "what_add_reprompt": "What should I add?",
        "already": "{item} is already on {list}.",
        "unsure": "I'm not sure what {raw} is, so I added it with a question mark to {list}. Please fix it in the "
                  "app.",
        "unsure_card": "Added {item} to {list}",
        "added": "Added {item} to {list}.",
        "what_check": "What should I check off on {list}?",
        "what_check_reprompt": "What should I check off?",
        "empty": "{list} is empty.",
        "not_found": "I could not find {item} on {list}.",
        "offer_add": "{item} is not on {list}. Shall I add it?",
        "offer_add_reprompt": "Shall I add {item} to {list}? Say yes or no.",
        "not_added": "Okay, I did not add it.",
        "recurring": "{item} repeats. Please check it off in the app.",
        "checked": "Checked off {item} on {list}.",
        "read_one": "{list} has 1 item: ",
        "read_many": "{list} has {n} items: ",
        "read_more": ", and {more} more.",
        "and": " and ",
        "card_title": "Family lists",
    },
    "nl": {
        "help": "Je kunt zeggen: zet hagelslag op Lidl, vink melk af op Appie, of: wat staat er op Lidl. "
                "Wat wil je doen?",
        "launch": "Wat wil je doen?",
        "not_allowed": "Sorry, deze skill is niet ingesteld voor jouw account.",
        "cannot": "Sorry, dat kan ik niet.",
        "error": "Sorry, ik kan de lijsten nu niet bereiken. Probeer het later nog eens.",
        "not_understood": "Sorry, dat heb ik niet begrepen. ",
        "bye": "Oké, tot ziens.",
        "which_list": "Welke lijst?",
        "which_list_reprompt": "Welke lijst? Bijvoorbeeld Lidl of Appie.",
        "unknown_list": "Ik ken de lijst {raw} niet. ",
        "what_add": "Wat moet ik op {list} zetten?",
        "what_add_reprompt": "Wat moet ik erop zetten?",
        "already": "{item} stond al op {list}.",
        "unsure": "Ik weet niet zeker wat je bedoelt, ik heb '{item}' op {list} gezet.",
        "unsure_card": "'{item}' op {list} gezet. Pas het aan in de app.",
        "added": "{item} staat op {list}.",
        "what_check": "Wat moet ik afvinken op {list}?",
        "what_check_reprompt": "Wat moet ik afvinken?",
        "empty": "{list} is leeg.",
        "not_found": "Ik kan {item} niet vinden op {list}.",
        "offer_add": "{item} staat niet op {list}. Zal ik het erop zetten?",
        "offer_add_reprompt": "Zal ik {item} op {list} zetten? Zeg ja of nee.",
        "not_added": "Oké, ik heb het er niet op gezet.",
        "recurring": "{item} herhaalt zich. Vink het af in de app.",
        "checked": "{item} is afgevinkt op {list}.",
        "read_one": "Op {list} staat 1 ding: ",
        "read_many": "Op {list} staan {n} dingen: ",
        "read_more": ", en nog {more}.",
        "and": " en ",
        "card_title": "Onze lijsten",
    },
}


def language(locale: str | None) -> str:
    """"nl" for a Dutch locale (nl-NL, nl-BE), else "en"."""
    return "nl" if (locale or "").lower().startswith("nl") else "en"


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


def _join(names: list[str], word: str = " and ") -> str:
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + word + names[-1]


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:]


class Skill:
    def __init__(self, lists: list[ListEntry], vocabulary: list[tuple[str, int]], task_lists,
                 item_synonyms: dict[str, str] | None = None, log_file: str | None = None,
                 allowed_users: list[str] | None = None, read_max: int = 20, now=None,
                 request_log_days: int = 7):
        self.task_lists = task_lists
        self.log_file = log_file
        # every request and the answer, one file per day (requests/requests-YYYY-MM-DD.jsonl next to the action log;
        # the folder holds nothing else, so a read-only file server can hand it to the home server),
        # files older than request_log_days are deleted; 0 = off
        self.request_log_days = request_log_days
        self.allowed_users = set(allowed_users or [])
        self.read_max = read_max
        self._now = now or (lambda: dt.datetime.now(dt.timezone.utc))
        self._lang = "en"  # of the request being handled (the server handles one at a time)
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
        self.list_matchers = {"en": Matcher(list(self.by_spoken), translate=False),
                              "nl": Matcher(list(self.by_spoken), lang="nl")}

    def set_vocabulary(self, vocabulary: list[tuple[str, int]]) -> None:
        self.vocabulary = vocabulary
        self.matchers = {"en": Matcher(vocabulary, self.item_synonyms),
                         "nl": Matcher(vocabulary, self.item_synonyms, lang="nl")}

    @property
    def matcher(self) -> Matcher:
        """The vocabulary matcher for the language of the current request."""
        return self.matchers[self._lang]

    @property
    def list_matcher(self) -> Matcher:
        return self.list_matchers[self._lang]

    def _t(self, key: str, **values) -> str:
        return TEXTS[self._lang][key].format(**values)

    def _help(self, prefix: str = "") -> dict:
        return self._say(prefix + self._t("help"), end=False, reprompt=self._t("help"))

    # ---- entry point

    def handle(self, envelope: dict) -> dict:
        response = self._handle(envelope)
        try:
            self._log_request(envelope, response)
        except Exception:  # noqa: BLE001 - logging never breaks an answer
            log.exception("cannot write the request log")
        return response

    def _log_request(self, envelope: dict, response: dict) -> None:
        if not self.log_file or self.request_log_days <= 0:
            return
        request = envelope.get("request") or {}
        session = envelope.get("session") or {}
        intent = request.get("intent") or {}
        slots = {}
        for name, sl in (intent.get("slots") or {}).items():
            if not sl.get("value"):
                continue
            entry = {"value": sl.get("value")}
            for auth in ((sl.get("resolutions") or {}).get("resolutionsPerAuthority") or [])[:1]:
                entry["er"] = (auth.get("status") or {}).get("code")
                values = auth.get("values") or []
                if values:
                    entry["er_value"] = ((values[0].get("value") or {}).get("name"))
            slots[name] = entry
        out = (response or {}).get("response") or {}
        record = {"time": self._now().astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                  "locale": request.get("locale"), "type": request.get("type"), "intent": intent.get("name"),
                  "slots": slots or None, "new_session": session.get("new"),
                  "pending": ((session.get("attributes") or {}).get("pending") or {}).get("intent"),
                  "said": (out.get("outputSpeech") or {}).get("text"), "end": out.get("shouldEndSession"),
                  "user": getattr(self, "_user", "")}
        if request.get("type") == "SessionEndedRequest":
            record["reason"] = request.get("reason")
            record["error"] = (request.get("error") or {}).get("message")
        record = {k: v for k, v in record.items() if v is not None}
        folder = os.path.join(os.path.dirname(os.path.abspath(self.log_file)), "requests")
        os.makedirs(folder, mode=0o700, exist_ok=True)
        today = self._now().astimezone(dt.timezone.utc).date()
        files.append_private(os.path.join(folder, f"requests-{today.isoformat()}.jsonl"),
                             json.dumps(record, ensure_ascii=False))
        oldest = today - dt.timedelta(days=self.request_log_days - 1)
        for name in os.listdir(folder):
            m = re.fullmatch(r"requests-(\d{4}-\d{2}-\d{2})\.jsonl", name)
            if m and dt.date.fromisoformat(m.group(1)) < oldest:
                os.remove(os.path.join(folder, name))

    def _handle(self, envelope: dict) -> dict:
        request = envelope.get("request") or {}
        kind = request.get("type")
        self._lang = language(request.get("locale"))
        session = envelope.get("session") or {}
        attrs = session.get("attributes") or {}
        user = (((envelope.get("context") or {}).get("System") or {}).get("user") or {}).get("userId") \
            or (session.get("user") or {}).get("userId") or ""
        self._user = hashlib.sha256(user.encode()).hexdigest()[:10] if user else ""
        if self.allowed_users and user not in self.allowed_users:
            self._log({"intent": kind, "result": "user not allowed"})
            return self._say(self._t("not_allowed"))
        if kind == "LaunchRequest":
            # short question; the list of commands only when nothing is said (reprompt) or on "help"
            return self._say(self._t("launch"), end=False, reprompt=self._t("help"))
        if kind == "SessionEndedRequest":
            return {"version": "1.0", "response": {}}
        if kind != "IntentRequest":
            return self._say(self._t("cannot"))
        intent = request.get("intent") or {}
        name = intent.get("name") or ""
        try:
            return self._intent(name, intent, attrs.get("pending"))
        except Exception:  # noqa: BLE001 - the family hears a short sorry, the details go to the service log
            log.exception("intent %s failed", name)
            self._log({"intent": name, "result": "error"})
            return self._say(self._t("error"))

    def _intent(self, name: str, intent: dict, pending: dict | None) -> dict:
        item = _slot(intent, "Item")
        lst = _slot(intent, "List")
        if pending and pending.get("intent") == "OfferAdd":
            if name == "AMAZON.YesIntent":
                self._log({"intent": "OfferAdd", "list": (pending.get("list") or {}).get("value"),
                           "raw": (pending.get("item") or {}).get("value"), "result": "yes"})
                return self.add_item(pending.get("item"), pending.get("list"))
            if name in ("AMAZON.NoIntent", "AMAZON.StopIntent", "AMAZON.CancelIntent"):
                self._log({"intent": "OfferAdd", "list": (pending.get("list") or {}).get("value"),
                           "raw": (pending.get("item") or {}).get("value"), "result": "no"})
                return self._say(self._t("not_added"))
            pending = None  # something else was said: handle it as a new request
        if name in ("AMAZON.YesIntent", "AMAZON.NoIntent"):
            return self._help(self._t("not_understood"))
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
            return self._help(self._t("not_understood"))
        if name == "AMAZON.HelpIntent":
            return self._help()
        if name in ("AMAZON.StopIntent", "AMAZON.CancelIntent", "AMAZON.NavigateHomeIntent"):
            return self._say(self._t("bye"))
        return self._help(self._t("not_understood"))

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
                e = self.by_spoken.get(clean(text, self._lang)) or self.by_spoken.get(phonetic.normalize(text))
                if e:
                    return e, raw
        m = self.list_matcher.match(raw)
        return (self.by_spoken[m.item] if m.item else None), raw

    def _ask_list(self, intent: str, item: dict | None, why: str = "") -> dict:
        pending = {"intent": intent, "need": "list", "item": {"value": item["value"],
                   "resolutions": item.get("resolutions")} if item else None}
        return self._say(why + self._t("which_list"), end=False, reprompt=self._t("which_list_reprompt"),
                         attrs={"pending": pending})

    def _unknown_list(self, intent: str, item: dict | None, raw: str) -> dict:
        return self._ask_list(intent, item, self._t("unknown_list", raw=raw))

    # ---- intents

    def add_item(self, item: dict | None, lst: dict | None) -> dict:
        entry, list_raw = self.resolve_list(lst)
        if lst and entry is None:
            return self._unknown_list("AddItem", item, list_raw)
        if entry is None:
            return self._ask_list("AddItem", item)
        if not item:
            return self._say(self._t("what_add", list=entry.name), end=False, reprompt=self._t("what_add_reprompt"),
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
        title = _capital(clean(raw, self._lang)) + UNSURE if unsure else chosen
        record = {"intent": "AddItem", "list": entry.name, "raw": raw, "item": title, "score": score,
                  "method": method}
        existing = open_by_norm.get(phonetic.normalize(title.removesuffix(UNSURE))) if not unsure \
            else open_by_norm.get(phonetic.normalize(title))
        if existing is not None:
            self._log({**record, "result": "already there"})
            return self._say(self._t("already", item=existing.title, list=entry.name))
        self.task_lists.add(entry.uid, title)
        self._log({**record, "result": "added"})
        if unsure:
            return self._say(self._t("unsure", raw=clean(raw, self._lang), item=title, list=entry.name),
                             card=self._t("unsure_card", item=title, list=entry.name))
        return self._say(self._t("added", item=title, list=entry.name))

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
            return self._say(self._t("what_check", list=entry.name), end=False,
                             reprompt=self._t("what_check_reprompt"),
                             attrs={"pending": {"intent": "CheckItem", "need": "item", "list": {
                                 "value": entry.name, "resolutions": _er_for(entry)}}})
        raw = item["value"]
        open_tasks = self.task_lists.open_tasks(entry.uid)
        if not open_tasks:
            self._log({"intent": "CheckItem", "list": entry.name, "raw": raw, "result": "list empty"})
            return self._say(self._t("empty", list=entry.name))
        by_norm = {}
        for t in open_tasks:
            by_norm.setdefault(phonetic.normalize(t.title), t)
            by_norm.setdefault(phonetic.normalize(t.title.removesuffix(UNSURE)), t)
        _, canonical = _resolved(item)
        task = by_norm.get(phonetic.normalize(canonical)) if canonical else None
        score, method = (1.0, "alexa") if task else (0.0, "")
        if task is None:
            m = Matcher([t.title for t in open_tasks], self._open_synonyms(open_tasks), lang=self._lang).match(raw)
            if m.item:
                task, score, method = next(t for t in open_tasks if t.title == m.item), m.score, m.method
            else:
                score, method = m.score, m.method
        if task is None:
            known = canonical or self.matcher.match(raw).item
            self._log({"intent": "CheckItem", "list": entry.name, "raw": raw, "item": known, "score": score,
                       "method": method, "result": "not found, offered to add" if known else "not found"})
            if known:
                # Alexa may hear "add" as "check off": offer to add a known item that is not on the list
                pending = {"intent": "OfferAdd", "item": {"value": raw, "resolutions": item.get("resolutions")},
                           "list": {"value": entry.name, "resolutions": _er_for(entry)}}
                return self._say(self._t("offer_add", item=known, list=entry.name), end=False,
                                 reprompt=self._t("offer_add_reprompt", item=known, list=entry.name),
                                 attrs={"pending": pending})
            return self._say(self._t("not_found", item=clean(raw, self._lang), list=entry.name))
        return self._complete(entry, task, raw, score, method)

    def _open_synonyms(self, open_tasks) -> dict[str, str]:
        """Spoken forms (config) and English words of items that are open in the list."""
        titles = {phonetic.normalize(t.title): t.title for t in open_tasks}
        return {k: titles[phonetic.normalize(v)] for k, v in self.item_synonyms.items()
                if phonetic.normalize(v) in titles}

    def _find_everywhere(self, item: dict):
        """(list, task) when the item is open on exactly one list, said exactly (or resolved by Alexa)."""
        _, canonical = _resolved(item)
        wanted = {phonetic.normalize(x) for x in (canonical, clean(item["value"], self._lang)) if x}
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
            return self._say(self._t("recurring", item=task.title))
        self.task_lists.complete(entry.uid, task)
        self._log({**record, "result": "completed"})
        return self._say(self._t("checked", item=task.title, list=entry.name))

    def read_list(self, lst: dict | None) -> dict:
        entry, list_raw = self.resolve_list(lst)
        if lst and entry is None:
            return self._unknown_list("ReadList", None, list_raw)
        if entry is None:
            return self._ask_list("ReadList", None)
        titles = [t.title for t in self.task_lists.open_tasks(entry.uid)]
        self._log({"intent": "ReadList", "list": entry.name, "raw": list_raw, "result": f"{len(titles)} open"})
        if not titles:
            return self._say(self._t("empty", list=entry.name))
        said = titles[:self.read_max]
        more = len(titles) - len(said)
        text = self._t("read_one" if len(titles) == 1 else "read_many", list=entry.name, n=len(titles))
        text += _join(said, self._t("and")) + (self._t("read_more", more=more) if more else ".")
        return self._say(text, card=f"{entry.name}:\n" + "\n".join(titles))

    # ---- helpers

    def _say(self, text: str, end: bool = True, reprompt: str | None = None, attrs: dict | None = None,
             card: str | None = None) -> dict:
        response: dict = {"outputSpeech": {"type": "PlainText", "text": text}, "shouldEndSession": end}
        if reprompt and not end:
            response["reprompt"] = {"outputSpeech": {"type": "PlainText", "text": reprompt}}
        if card:
            response["card"] = {"type": "Simple", "title": self._t("card_title"), "content": card}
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
