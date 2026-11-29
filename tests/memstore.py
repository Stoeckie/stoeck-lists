"""An in-memory EteSync store (from mstodo2etesync) with the interface of etesync.EtebaseStore (etags, atomic transactions)."""

from __future__ import annotations

import copy
import msgpack
import secrets

from stoeck_lists.etesync import CollectionInfo, ConflictError, ItemInfo, Pending, StoreError


def _uid() -> str:
    return secrets.token_urlsafe(24)[:32]


class MemoryStore:
    server = "fake://etesync"
    username = "tester"

    def __init__(self):
        self.cols: dict[str, dict] = {}  # uid -> {"name", "readonly", "deleted", "items": {uid: ItemInfo}}
        self.commits = 0
        self.writes: list[tuple[str, str, str]] = []  # (collection, item, kind)
        self.changed_at: dict[tuple[str, str], int] = {}
        self.clock = 0
        self.listed: dict[tuple[str, str], str] = {}
        self.listings = 0
        self.fail_next = 0  # the next calls of changes/commit raise (an expired session)

    # test helpers
    def add_collection(self, name: str, readonly: bool = False) -> str:
        uid = _uid()
        self.cols[uid] = {"name": name, "readonly": readonly, "deleted": False, "items": {}}
        return uid

    def put(self, col: str, content: bytes, meta: dict | None = None) -> str:
        uid = _uid()
        meta = meta or {"name": uid, "mtime": 1}
        self.cols[col]["items"][uid] = ItemInfo(uid, _uid(), False, meta, msgpack.packb(meta), content)
        self.writes.append((col, uid, "put"))
        self.touch(col, uid)
        return uid

    def edit(self, col: str, uid: str, content: bytes) -> None:
        """Someone else (Tasks.org) changes an item."""
        info = self.cols[col]["items"][uid]
        self.cols[col]["items"][uid] = ItemInfo(uid, _uid(), False, info.meta, info.meta_raw, content)
        self.writes.append((col, uid, "edit"))
        self.touch(col, uid)

    def live(self, col: str) -> dict[str, ItemInfo]:
        return {u: i for u, i in self.cols[col]["items"].items() if not i.deleted}

    def snapshot(self):
        return copy.deepcopy(self.cols)

    def by_name(self, name: str) -> str:
        return next(u for u, c in self.cols.items() if c["name"] == name and not c["deleted"])

    # the interface
    def collections(self):
        return [CollectionInfo(u, c["name"], {"name": c["name"]}, c["readonly"])
                for u, c in self.cols.items() if not c["deleted"]]

    def items(self, col):
        return [copy.deepcopy(i) for i in self.cols[col]["items"].values()]

    def create_collection(self, name):
        return CollectionInfo(self.add_collection(name), name, {"name": name})

    def delete_collection(self, col):
        self.cols[col]["deleted"] = True

    def _meta(self, meta):
        if isinstance(meta, (bytes, bytearray)):
            return msgpack.unpackb(meta, raw=False), bytes(meta)
        return dict(meta), msgpack.packb(meta)

    def new_item(self, col, meta, content, refold):
        m, raw = self._meta(meta)
        return Pending(_uid(), "new", {"meta": m, "raw": raw, "content": content, "base": None})

    def change_item(self, col, uid, meta, content, refold):
        m, raw = self._meta(meta)
        # like EtebaseStore: based on the version last listed, so a change made meanwhile is a conflict
        base = self.listed.get((col, uid), self.cols[col]["items"][uid].etag)
        return Pending(uid, "change", {"meta": m, "raw": raw, "content": content, "base": base})

    def delete_item(self, col, uid):
        cur = self.cols[col]["items"][uid]
        return Pending(uid, "delete", {"meta": cur.meta, "raw": cur.meta_raw, "content": cur.content,
                                       "base": cur.etag})

    def commit(self, col, pending):
        if self.fail_next:
            self.fail_next -= 1
            raise StoreError("Unauthorized")
        c = self.cols[col]
        if c["readonly"]:
            raise StoreError("read-only")
        for p in pending:
            if p.obj["base"] is not None and c["items"][p.uid].etag != p.obj["base"]:
                raise ConflictError(f"{p.uid} changed")
        etags = {}
        for p in pending:
            info = ItemInfo(p.uid, _uid(), p.kind == "delete", p.obj["meta"], p.obj["raw"], p.obj["content"])
            c["items"][p.uid] = info
            etags[p.uid] = info.etag
            self.writes.append((col, p.uid, p.kind))
            self.touch(col, p.uid)
        self.commits += 1
        return etags

    def changes(self, col, stoken):
        """Like EtebaseStore.changes: only what changed since [stoken] (a commit counter here)."""
        if self.fail_next:
            self.fail_next -= 1
            raise StoreError("Unauthorized")
        since = int(stoken or 0)
        changed = [copy.deepcopy(i) for u, i in self.cols[col]["items"].items()
                   if self.changed_at.get((col, u), 0) > since]
        self.listings += 1
        for i in changed:
            self.listed[(col, i.uid)] = i.etag
        return changed, str(self.clock)

    def touch(self, col, uid):
        self.clock += 1
        self.changed_at[(col, uid)] = self.clock
