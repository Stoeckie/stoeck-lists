"""The task lists on EteSync: open tasks of a list, adding and completing tasks, the vocabulary.

The store is etesync.EtebaseStore (or an in-memory one in the tests). Items of a list are cached and only the
changes since the last stoken are fetched. A failing call logs in again once (the session may have expired) and is
retried; a conflict (someone changed the task meanwhile) is retried after fetching the changes.
"""

from __future__ import annotations

import datetime as dt
import threading
import uuid
from collections import Counter
from dataclasses import dataclass

from . import phonetic, vtodo
from .etesync import ConflictError, ItemInfo, now_ms
from .matching import UNSURE

ATTACHMENT_TYPE = "org.tasks.attachment"  # meta type of Tasks.org attachment items: not tasks


@dataclass
class Task:
    item_uid: str
    view: vtodo.TaskView
    info: ItemInfo

    @property
    def title(self) -> str:
        return self.view.title

    @property
    def open(self) -> bool:
        return not self.view.completed


class TaskLists:
    def __init__(self, connect, now=None):
        """[connect]: returns a logged-in store; called again when a call fails."""
        self._connect = connect
        self._store = None
        self._cache: dict[str, dict] = {}  # collection -> {"stoken", "items": {uid: ItemInfo}}
        self._lock = threading.RLock()
        self._now = now or (lambda: dt.datetime.now(dt.timezone.utc))

    @property
    def store(self):
        if self._store is None:
            self._store = self._connect()
        return self._store

    def _retry(self, fn):
        with self._lock:
            try:
                return fn()
            except ConflictError:
                raise
            except Exception:  # noqa: BLE001 - expired session, dropped connection: log in again once
                self._store = None
                self._cache.clear()
                return fn()

    def collections(self):
        return self._retry(lambda: self.store.collections())

    def _sync(self, col: str) -> dict[str, ItemInfo]:
        entry = self._cache.setdefault(col, {"stoken": None, "items": {}})
        changes = getattr(self.store, "changes", None)
        if changes is None:
            items, stoken = self.store.items(col), None
            entry["items"] = {}
        else:
            items, stoken = changes(col, entry["stoken"])
        for info in items:
            entry["items"][info.uid] = info
        entry["stoken"] = stoken
        return entry["items"]

    def tasks(self, col: str) -> list[Task]:
        """Every task of the list (open and completed), in list order."""
        def run():
            out = []
            for info in self._sync(col).values():
                if info.deleted or info.content is None or info.error:
                    continue
                if (info.meta or {}).get("type") == ATTACHMENT_TYPE:
                    continue
                v = vtodo.view(info.content)
                if v is None or not v.title:
                    continue
                out.append(Task(info.uid, v, info))
            out.sort(key=lambda t: (t.view.sort_order is None, t.view.sort_order or 0, t.view.created, t.title))
            return out
        return self._retry(run)

    def open_tasks(self, col: str) -> list[Task]:
        return [t for t in self.tasks(col) if t.open]

    def add(self, col: str, title: str) -> Task | None:
        """Adds an open task; the new one, or None if it is not listed right after the upload."""
        uid = str(uuid.uuid4())

        def run():
            tasks = self.tasks(col)
            done = next((t for t in tasks if t.view.uid == uid), None)
            if done is not None:  # a retry after an upload whose answer got lost: do not add it twice
                return done
            orders = [t.view.sort_order for t in tasks if t.open and t.view.sort_order is not None]
            _, content = vtodo.new_vtodo(title, self._now(), max(orders) + 1 if orders else None, uid=uid)
            pending = self.store.new_item(col, {"name": uid, "mtime": now_ms()}, content, vtodo.refold)
            self.store.commit(col, [pending])
            return next((t for t in self.tasks(col) if t.item_uid == pending.uid), None)
        return self._retry(run)

    def complete(self, col: str, task: Task) -> None:
        def attempt(t: Task):
            content = vtodo.complete(t.info.content, self._now())
            meta = dict(t.info.meta or {})
            meta["mtime"] = now_ms()
            meta.setdefault("name", t.view.uid)
            pending = self.store.change_item(col, t.item_uid, meta, content, vtodo.refold)
            self.store.commit(col, [pending])
            self._sync(col)

        def run():
            try:
                attempt(task)
            except ConflictError:
                # changed meanwhile (Tasks.org synced): take the new version, unless it is done already
                fresh = next((t for t in self.tasks(col) if t.item_uid == task.item_uid), None)
                if fresh is None or not fresh.open:
                    return
                attempt(fresh)
        self._retry(run)

    def vocabulary(self, collections: list[str], limit: int,
                   weights: dict[str, int] | None = None) -> list[tuple[str, int]]:
        """Unique task titles of [collections] (open and completed), most frequent first; a task in collection uid
        counts [weights][uid] times (default 1), so the main lists come first in the model."""
        counts: Counter[str] = Counter()
        spelling: dict[str, Counter[str]] = {}
        for col in collections:
            for t in self.tasks(col):
                title = " ".join(t.title.split())
                if title.endswith(UNSURE) or not (1 <= len(title) <= 60) or len(title.split()) > 6:
                    continue
                norm = phonetic.normalize(title)
                if not norm:
                    continue
                counts[norm] += (weights or {}).get(col, 1)
                spelling.setdefault(norm, Counter())[title] += 1
        ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]
        # the most used spelling; on a tie the one starting with a capital (as typed in Tasks.org)
        return [(max(spelling[n].items(), key=lambda kv: (kv[1], kv[0][:1].isupper(), kv[0]))[0], c)
                for n, c in ranked]

