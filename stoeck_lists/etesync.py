"""EteSync access (from mstodo2etesync) through the etebase library, with every written item checked before it is uploaded.

The released etebase library (Python binding 0.32, etebase-rs up to c0c74b7) stores content that has repeated
16-64 KiB chunks with wrong chunk indices: such an item cannot be read back (readers panic or report an invalid chunk
index). Every item this tool writes is therefore read back from its local encrypted revision before upload; when that
fails it is built again, folded at other line positions (same iCalendar after unfolding), so no unreadable item is
ever uploaded. See README, "The etebase chunk bug".
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

TYPE_TASKS = "etebase.vtodo"
ATTEMPTS = 6


class StoreError(Exception):
    pass


class ConflictError(StoreError):
    pass


class UnreadableAfterWrite(StoreError):
    pass


@dataclass
class CollectionInfo:
    uid: str
    name: str
    meta: dict
    readonly: bool = False


@dataclass
class ItemInfo:
    uid: str
    etag: str
    deleted: bool
    meta: dict | None
    meta_raw: bytes
    content: bytes | None
    error: str | None = None


@dataclass
class Pending:
    uid: str
    kind: str  # new, change, delete
    obj: object = field(repr=False, default=None)


def now_ms() -> int:
    return int(time.time() * 1000)


def _reads_back(read, content: bytes) -> bool:
    try:
        return bytes(read()) == content
    except (KeyboardInterrupt, SystemExit, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - the binding raises a PanicException (a BaseException) for this bug
        return False


class EtebaseStore:
    """The real server."""

    def __init__(self, server: str, username: str, password: str, client_name: str = "stoeck-lists"):
        import etebase  # imported here so that the rest (and its tests) does not need the library

        self._etebase = etebase
        try:
            self._account = etebase.Account.login(etebase.Client(client_name, server), username, password)
        except Exception as e:  # noqa: BLE001
            raise StoreError(f"EteSync login failed: {e}") from None
        self.server = server
        self.username = username
        self._cm = self._account.get_collection_manager()
        self._cols: dict[str, object] = {}
        self._ims: dict[str, object] = {}
        self._listed: dict[tuple[str, str], object] = {}

    def _im(self, col_uid: str):
        if col_uid not in self._ims:
            self._ims[col_uid] = self._cm.get_item_manager(self._col(col_uid))
        return self._ims[col_uid]

    def _col(self, col_uid: str):
        if col_uid not in self._cols:
            self._cols[col_uid] = self._cm.fetch(col_uid)
        return self._cols[col_uid]

    def collections(self) -> list[CollectionInfo]:
        e = self._etebase
        out = []
        stoken = None
        while True:
            response = self._cm.list(TYPE_TASKS, e.FetchOptions().stoken(stoken).limit(50))
            for col in response.data:
                if col.deleted:
                    continue
                self._cols[col.uid] = col
                try:
                    meta = col.meta
                except Exception:  # noqa: BLE001
                    meta = {}
                out.append(CollectionInfo(col.uid, str(meta.get("name") or ""), meta,
                                          readonly=col.access_level == e.CollectionAccessLevel.ReadOnly))
            stoken = response.stoken
            if response.done:
                return out

    def items(self, col_uid: str) -> list[ItemInfo]:
        return self.changes(col_uid, None)[0]

    def changes(self, col_uid: str, stoken: str | None) -> tuple[list[ItemInfo], str | None]:
        """The items changed since [stoken] (all of them for None), and the stoken to ask with next time."""
        e = self._etebase
        im = self._im(col_uid)
        out = []
        while True:
            response = im.list(e.FetchOptions().stoken(stoken).limit(50))
            for it in response.data:
                inner = it._inner
                uid = inner.get_uid()
                self._listed[(col_uid, uid)] = it
                info = ItemInfo(uid=uid, etag=inner.get_etag(), deleted=inner.is_deleted(), meta=None,
                                meta_raw=b"", content=None)
                try:
                    info.meta_raw = bytes(inner.get_meta_raw())
                    info.meta = e.msgpack_decode(info.meta_raw)
                    if not isinstance(info.meta, dict):
                        info.meta, info.error = None, "metadata is not a map"
                except (KeyboardInterrupt, SystemExit):
                    raise
                except BaseException as ex:  # noqa: BLE001
                    info.error = f"unreadable metadata ({ex})"
                if info.error is None and not info.deleted:
                    try:
                        info.content = bytes(inner.get_content())
                    except (KeyboardInterrupt, SystemExit):
                        raise
                    except BaseException as ex:  # noqa: BLE001 - also the PanicException of the chunk bug
                        info.error = f"unreadable content ({str(ex).splitlines()[0] if str(ex) else type(ex).__name__})"
                out.append(info)
            stoken = response.stoken
            if response.done:
                return out, stoken

    def create_collection(self, name: str) -> CollectionInfo:
        col = self._cm.create(TYPE_TASKS, {"name": name, "mtime": now_ms()}, b"")
        self._cm.upload(col)
        self._cols[col.uid] = col
        return CollectionInfo(col.uid, name, {"name": name})

    def delete_collection(self, col_uid: str) -> None:
        col = self._cm.fetch(col_uid)
        col.delete()
        self._cm.upload(col)

    def _pack(self, meta) -> bytes:
        return bytes(meta) if isinstance(meta, (bytes, bytearray)) else self._etebase.msgpack_encode(meta)

    def new_item(self, col_uid: str, meta, content: bytes, refold) -> Pending:
        """A new item (not uploaded yet) with [meta] (a map, or packed) and [content], checked to read back."""
        im = self._im(col_uid)
        packed = self._pack(meta)
        for attempt in range(ATTEMPTS):
            data = content if attempt == 0 else refold(content, attempt)
            it = im.create_raw(packed, data)
            if _reads_back(it._inner.get_content, data):
                return Pending(it.uid, "new", it)
        raise UnreadableAfterWrite("the etebase library cannot store this content readably")

    def change_item(self, col_uid: str, uid: str, meta, content: bytes, refold) -> Pending:
        """Listed item [uid] with new [meta] and [content] (not uploaded yet), checked to read back."""
        im = self._im(col_uid)
        listed = self._listed[(col_uid, uid)]
        etag = listed._inner.get_etag()
        packed = self._pack(meta)
        for attempt in range(ATTEMPTS):
            data = content if attempt == 0 else refold(content, attempt)
            if attempt == 0:
                it = listed
            else:
                # a failed read-back leaves the object unusable: start again from the server's revision
                it = im.fetch(uid)
                if it._inner.get_etag() != etag:
                    raise ConflictError(f"item {uid} changed on the server meanwhile")
            it._inner.set_meta_raw(packed)
            it._inner.set_content(data)
            if _reads_back(it._inner.get_content, data):
                self._listed[(col_uid, uid)] = it
                return Pending(uid, "change", it)
        raise UnreadableAfterWrite("the etebase library cannot store this content readably")

    def delete_item(self, col_uid: str, uid: str) -> Pending:
        it = self._listed[(col_uid, uid)]
        meta = self._etebase.msgpack_decode(bytes(it._inner.get_meta_raw()))
        if isinstance(meta, dict):
            meta["mtime"] = now_ms()
            it._inner.set_meta_raw(self._etebase.msgpack_encode(meta))
        it._inner.delete()
        return Pending(uid, "delete", it)

    def commit(self, col_uid: str, pending: list[Pending]) -> dict[str, str]:
        """Uploads [pending] in one transaction: all or nothing, and nothing if one of them changed meanwhile."""
        if not pending:
            return {}
        try:
            self._im(col_uid).transaction([p.obj for p in pending])
        except Exception as e:  # noqa: BLE001
            # the binding has one exception type; the server's 409 for a stale etag reads "Items failed to validate"
            if any(k in str(e).lower() for k in ("conflict", "failed to validate", "409")):
                raise ConflictError(f"changed on the server meanwhile: {e}") from None
            raise StoreError(str(e)) from None
        return {p.uid: p.obj._inner.get_etag() for p in pending}
