"""VTODOs as Tasks.org reads them: new tasks, and completing an existing one by editing its own text.

Completing never rebuilds a task: the stored text is split into its physical lines, only the lines of STATUS,
COMPLETED, PERCENT-COMPLETE, LAST-MODIFIED and DTSTAMP of the task's VTODO are replaced (or added), and every other
line - unknown properties, X- lines, VALARMs, folding - stays byte for byte as it was.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass

from . import __version__, ical

# Tasks.org adds its default reminders to a task without VALARM unless the PRODID is one of a client that
# synchronizes reminders (iCalendar.supportsReminders matches "tasks.org"). New items of this skill have no reminder
# on purpose, so the PRODID says so. Tasks.org reads the PRODID from the raw text up to the first line break: it must
# not be folded (<= 75 octets).
PRODID = f"-//stoeck-lists//{__version__} (reminders as VALARM like tasks.org)//EN"
assert len("PRODID:" + PRODID) <= 75


def utc(moment: dt.datetime) -> str:
    return moment.astimezone(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def new_vtodo(title: str, now: dt.datetime, sort_order: int | None = None, uid: str | None = None) -> tuple[str, bytes]:
    """(UID, content) of a new open task."""
    uid = uid or str(uuid.uuid4())
    stamp = utc(now)
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", ical.prop("PRODID", PRODID), "BEGIN:VTODO",
             ical.prop("DTSTAMP", stamp), ical.prop("UID", ical.escape_text(uid)), ical.prop("CREATED", stamp),
             ical.prop("LAST-MODIFIED", stamp), ical.prop("SUMMARY", ical.escape_text(title)),
             ical.prop("STATUS", "NEEDS-ACTION")]
    if sort_order is not None:
        lines.append(ical.prop("X-APPLE-SORT-ORDER", str(sort_order)))
    lines += ["END:VTODO", "END:VCALENDAR"]
    return uid, ical.serialize(lines)


@dataclass
class TaskView:
    """What the skill needs to know about one VTODO."""
    uid: str
    title: str
    status: str
    completed: bool
    sort_order: int | None
    created: str
    recurring: bool
    parent: str | None


def view(content: bytes) -> TaskView | None:
    """The first VTODO of [content], or None when it has none or is not iCalendar."""
    try:
        root = ical.parse(content)
    except (ValueError, UnicodeDecodeError):
        return None
    todo = next(root.walk("VTODO"), None)
    if todo is None:
        return None
    status = (todo.text("STATUS") or "NEEDS-ACTION").strip().upper()
    completed = status in ("COMPLETED", "CANCELLED") or todo.get("COMPLETED") is not None
    sort = todo.text("X-APPLE-SORT-ORDER")
    try:
        sort_order = int(sort) if sort is not None else None
    except ValueError:
        sort_order = None
    parent = None
    for rel in todo.all("RELATED-TO"):
        if rel.params.get("RELTYPE", "PARENT").upper() == "PARENT":
            parent = rel.text()
    return TaskView(uid=todo.text("UID") or "", title=(todo.text("SUMMARY") or "").strip(), status=status,
                    completed=completed, sort_order=sort_order, created=todo.text("CREATED") or "",
                    recurring=todo.get("RRULE") is not None, parent=parent)


def _logical_lines(content: bytes) -> list[list[bytes]]:
    """The content as logical lines, each the list of its physical lines (without line breaks), unchanged."""
    physical = content.replace(b"\r\n", b"\n").split(b"\n")
    if physical and physical[-1] == b"":
        physical.pop()
    out: list[list[bytes]] = []
    for line in physical:
        if line[:1] in (b" ", b"\t") and out:
            out[-1].append(line)
        else:
            out.append([line])
    return out


def _name(logical: list[bytes]) -> str:
    text = b"".join(p if i == 0 else p[1:] for i, p in enumerate(logical)).decode("utf-8", "replace")
    end = min([i for i in (text.find(":"), text.find(";")) if i >= 0], default=len(text))
    return text[:end].strip().upper()


def _value(logical: list[bytes]) -> str:
    text = b"".join(p if i == 0 else p[1:] for i, p in enumerate(logical)).decode("utf-8", "replace")
    return text.split(":", 1)[1] if ":" in text else ""


REPLACED = ("STATUS", "COMPLETED", "PERCENT-COMPLETE", "LAST-MODIFIED", "DTSTAMP")


def complete(content: bytes, now: dt.datetime) -> bytes:
    """[content] with its (first) VTODO completed at [now]; everything else unchanged. Raises ValueError."""
    if view(content) is None:
        raise ValueError("no VTODO")
    stamp = utc(now)
    new = {"STATUS": "STATUS:COMPLETED", "COMPLETED": f"COMPLETED:{stamp}", "PERCENT-COMPLETE": "PERCENT-COMPLETE:100",
           "LAST-MODIFIED": f"LAST-MODIFIED:{stamp}", "DTSTAMP": f"DTSTAMP:{stamp}"}
    lines = _logical_lines(content)
    out: list[list[bytes]] = []
    depth = 0  # 1 = directly in the first VTODO, >1 = in one of its sub-components (VALARM)
    done_todo = False
    seen: set[str] = set()
    insert_at: int | None = None
    for logical in lines:
        name = _name(logical)
        if name == "BEGIN":
            kind = _value(logical).strip().upper()
            if depth == 0 and kind == "VTODO" and not done_todo:
                depth = 1
            elif depth >= 1:
                if depth == 1 and insert_at is None:
                    insert_at = len(out)  # properties go before the first sub-component
                depth += 1
            out.append(logical)
            continue
        if name == "END" and depth >= 1:
            if depth == 1:
                if insert_at is None:
                    insert_at = len(out)
                done_todo = True
            depth -= 1
            out.append(logical)
            continue
        if depth == 1 and name in REPLACED:
            if name in seen:
                continue  # a second STATUS (invalid) would contradict the new one
            seen.add(name)
            out.append([new[name].encode()])
            continue
        out.append(logical)
    missing = [[new[n].encode()] for n in REPLACED if n not in seen]
    if insert_at is None:
        raise ValueError("unbalanced VTODO")
    out[insert_at:insert_at] = missing
    return b"".join(b"\r\n".join(logical) + b"\r\n" for logical in out)


def refold(content: bytes, attempt: int) -> bytes:
    """The same iCalendar folded at other positions (for the etebase chunk bug, see etesync.py)."""
    return ical.serialize(ical.normalized(content), seed=attempt)
