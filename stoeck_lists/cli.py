"""stoeck-lists serve | refresh-lists | make-model | test-utterance"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import threading

from . import __version__, config, files, model
from .config import ConfigError
from .matching import Matcher

log = logging.getLogger("stoeck_lists")

DATA_ENV = "STOECK_LISTS_DATA"
REFRESH_HOURS = 6


def connect(settings: config.Settings):
    from .etesync import EtebaseStore
    if not (settings.server and settings.username):
        raise ConfigError("server and username must be set in config.json")

    def login():
        return EtebaseStore(settings.server, settings.username, settings.password())
    return login


# Titles of tasks done in the past (e.g. the Microsoft To Do history), same format as vocabulary.json; written by
# hand or by a tool, never by refresh-lists. They help recognition and the model, but are not on any list.
HISTORY_FILE = "vocabulary_history.json"


def merge_history(live: list[tuple[str, int]], history: list[tuple[str, int]], limit: int) -> list[tuple[str, int]]:
    """[live] plus [history]: counts added per title (case-insensitive, live spelling wins), most frequent first."""
    counts: dict[str, int] = {}
    names: dict[str, str] = {}
    for name, count in live + history:
        key = " ".join(name.split()).casefold()
        if not key:
            continue
        names.setdefault(key, " ".join(name.split()))
        counts[key] = counts.get(key, 0) + count
    order = sorted(counts, key=lambda k: -counts[k])
    return [(names[k], counts[k]) for k in order[:limit]]


def list_weights(collections, priority: dict[str, int]) -> dict[str, int]:
    """uid -> the highest weight whose name part occurs in the collection name."""
    out = {}
    for c in collections:
        name = (getattr(c, "name", "") or "").casefold()
        hits = [w for part, w in priority.items() if part.casefold() in name]
        if hits:
            out[c.uid] = max(hits)
    return out


def refresh(settings: config.Settings, task_lists, out=print) -> tuple[list[config.ListEntry], list[tuple[str, int]]]:
    """Reads the account's lists and their task titles; writes lists.json and vocabulary.json."""
    collections = task_lists.collections()
    lists, notes = config.merge_lists(config.load_lists(settings.lists_file), collections)
    config.save_lists(settings.lists_file, lists)
    vocabulary = task_lists.vocabulary([c.uid for c in collections], settings.max_vocabulary,
                                       list_weights(collections, settings.priority_lists))
    vocabulary = merge_history(vocabulary, config.load_vocabulary(settings.path(HISTORY_FILE)), settings.max_vocabulary)
    config.save_vocabulary(settings.vocabulary_file, vocabulary)
    for n in notes:
        out("  " + n)
    return lists, vocabulary


def _task_lists(settings):
    from .tasks import TaskLists
    return TaskLists(connect(settings))


def cmd_refresh(args, settings) -> int:
    lists, vocabulary = refresh(settings, _task_lists(settings))
    print(f"{len(lists)} lists -> {settings.lists_file}")
    for e in lists:
        print(f"  {e.name}{' (read-only, not used)' if e.readonly else ''}: {', '.join(e.synonyms)}")
    print(f"{len(vocabulary)} items -> {settings.vocabulary_file}")
    print("  most frequent: " + ", ".join(n for n, _ in vocabulary[:15]))
    return 0


def cmd_make_model(args, settings) -> int:
    if args.offline:
        lists = config.load_lists(settings.lists_file)
        vocabulary = config.load_vocabulary(settings.vocabulary_file)
        if not lists:
            raise ConfigError(f"{settings.lists_file} is empty: run refresh-lists first (or leave out --offline)")
    else:
        lists, vocabulary = refresh(settings, _task_lists(settings))
    out_dir = args.out or settings.path("model")
    os.makedirs(out_dir, exist_ok=True)
    problems = 0
    for locale in model.LOCALES:
        data = model.interaction_model(lists, vocabulary, settings.item_synonyms,
                                       min(settings.max_vocabulary, model.MAX_ITEMS), locale)
        lm = data["interactionModel"]["languageModel"]
        types = {t["name"]: t["values"] for t in lm["types"]}
        path = os.path.join(out_dir, f"{locale}.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
            f.write("\n")
        print(f"{path}: {os.path.getsize(path) // 1024} KiB, invocation name {lm['invocationName']!r}; "
              f"LIST_NAME {len(types['LIST_NAME'])} values, LIST_ITEM {len(types['LIST_ITEM'])} values, "
              f"{sum(len(v['name'].get('synonyms', [])) for v in types['LIST_ITEM'])} synonyms")
        for problem in model.check(data, locale):
            print(f"  warning: {problem}")
            problems += 1
    return 1 if problems else 0


def cmd_test_utterance(args, settings) -> int:
    from .skill import Skill, language
    lists = config.load_lists(settings.lists_file)
    vocabulary = config.load_vocabulary(settings.vocabulary_file)
    task_lists = _task_lists(settings) if args.live else None
    skill = Skill(lists, vocabulary, task_lists, settings.item_synonyms)
    skill._lang = language(args.locale)
    entry, _ = skill.resolve_list({"value": args.list})
    print(f"list {args.list!r}: {entry.name if entry else 'NOT FOUND'}"
          + (f" ({entry.uid})" if entry else ""))
    boost = None
    open_titles: list[str] = []
    if args.live and entry:
        tasks = task_lists.tasks(entry.uid)
        boost = {skill.matcher.lookup(t.title) for t in tasks} - {None}
        open_titles = [t.title for t in tasks if t.open]
    m = skill.matcher.match(args.text, boost=boost)
    print(f"add  {args.text!r}: " + (f"{m.item!r}" if m.item else f"no clear match -> would add "
                                     f"{args.text.strip()[:1].upper() + args.text.strip()[1:]!r} + ' (?)'")
          + f"  score {m.score} ({m.method})")
    for name, score, how in m.candidates:
        print(f"     {score:.3f}  {name}  [{how}]")
    if args.live and entry:
        if m.item and any(t.lower() == m.item.lower() for t in open_titles):
            print(f"     {m.item} is already open on {entry.name}: nothing would be added")
        if open_titles:
            c = Matcher(open_titles, skill._open_synonyms(
                [t for t in task_lists.tasks(entry.uid) if t.open]), lang=skill._lang).match(args.text)
            print(f"check {args.text!r} against the {len(open_titles)} open tasks: "
                  + (repr(c.item) if c.item else "nothing") + f"  score {c.score} ({c.method})")
        else:
            print(f"check: {entry.name} has no open tasks")
    print(f"({len(vocabulary)} items in the vocabulary)")
    return 0 if entry else 1


def cmd_serve(args, settings) -> int:
    from .server import App, make_server, parse_listen
    from .skill import Skill
    from .verify import RequestVerifier, load_roots
    if not settings.skill_id:
        raise ConfigError("skill_id must be set in config.json")
    settings.password()  # fail early: missing or readable by others
    roots = load_roots(settings.ca_file) if settings.ca_file else None
    verifier = RequestVerifier(settings.skill_id, roots, cache_dir=settings.cert_cache)
    task_lists = _task_lists(settings)
    skill = Skill(config.load_lists(settings.lists_file), config.load_vocabulary(settings.vocabulary_file),
                  task_lists, settings.item_synonyms, settings.log_file, settings.allowed_users, settings.read_max)
    app = App(settings, verifier, skill)

    def refresher():
        stop = threading.Event()
        first = True
        while True:
            if not first or not args.no_refresh:
                try:
                    refresh(settings, task_lists, out=lambda s: log.info("refresh:%s", s))
                    app.reload_if_changed()
                    log.info("lists and vocabulary refreshed")
                except Exception as e:  # noqa: BLE001
                    log.warning("refresh failed (%s); keeping the previous lists", type(e).__name__)
            first = False
            stop.wait(REFRESH_HOURS * 3600)

    threading.Thread(target=refresher, daemon=True, name="refresh").start()
    host, port = parse_listen(args.listen or settings.listen)
    server = make_server(app, host, port)
    log.info("stoeck-lists %s listening on %s:%d", __version__, host, port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="stoeck-lists", description="Alexa skill backend for EteSync task lists")
    p.add_argument("--data", default=os.environ.get(DATA_ENV, "data"),
                   help=f"data directory with config.json (default ${DATA_ENV} or ./data)")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="run the skill endpoint")
    s.add_argument("--listen", help=f"host:port (default from config, {config.DEFAULT_LISTEN})")
    s.add_argument("--no-refresh", action="store_true", help="do not refresh lists and vocabulary at start")
    sub.add_parser("refresh-lists", help="read the account's lists and task titles into lists.json and "
                                         "vocabulary.json")
    m = sub.add_parser("make-model", help="write the interaction models (en-GB, en-US, nl-NL) from the live data")
    m.add_argument("--offline", action="store_true", help="use lists.json and vocabulary.json as they are")
    m.add_argument("--out", help="directory (default DATA/model)")
    t = sub.add_parser("test-utterance", help="show what a transcription would match")
    t.add_argument("text", help="the raw text as Alexa would hear it")
    t.add_argument("list", help="the spoken list name")
    t.add_argument("--live", action="store_true", help="also read the list (open tasks, duplicates); no changes")
    t.add_argument("--locale", default="en-GB", help="the request's locale: en-GB, en-US or nl-NL (default en-GB)")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        stream=sys.stderr)
    try:
        settings = config.load_settings(args.data)
        return {"serve": cmd_serve, "refresh-lists": cmd_refresh, "make-model": cmd_make_model,
                "test-utterance": cmd_test_utterance}[args.cmd](args, settings)
    except (ConfigError, files.InsecureFile) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
