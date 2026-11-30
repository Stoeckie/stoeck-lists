"""A small iCalendar (RFC 5545) writer and reader (from mstodo2etesync), no dependencies."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

CRLF = b"\r\n"
_CONTROL = re.compile(r"[\x00-\x08\x0a-\x1f\x7f]")


def escape_text(value: str) -> str:
    """Escapes a TEXT value (RFC 5545 3.3.11)."""
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    value = value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")
    return _CONTROL.sub("", value)


def unescape_text(value: str) -> str:
    out = []
    i = 0
    while i < len(value):
        c = value[i]
        if c == "\\" and i + 1 < len(value):
            n = value[i + 1]
            out.append("\n" if n in "nN" else n)
            i += 2
        else:
            out.append(c)
            i += 1
    return "".join(out)


def param_value(value: str) -> str:
    """A parameter value; quoted when it contains ':', ';' or ','. Quotes and control characters are dropped."""
    value = _CONTROL.sub("", value.replace('"', "").replace("\t", " "))
    return f'"{value}"' if any(c in value for c in ":;,") else value


def prop(name: str, value: str, params: list[tuple[str, str]] | tuple = ()) -> str:
    """A content line (not folded). [value] must already be escaped where its type needs it."""
    head = name + "".join(f";{k}={param_value(v)}" for k, v in params)
    return f"{head}:{value}"


def fold_lengths(seed: int | None):
    """Octets per physical line. Without a seed the usual 75; with one, varied lengths (see fold())."""
    if seed is None:
        while True:
            yield 75
    state = hashlib.sha256(b"stoeck-lists-fold-%d" % seed).digest()
    while True:
        for b in state:
            yield 40 + b % 35  # 40..74 octets, the continuation space included
        state = hashlib.sha256(state).digest()


def fold(line: str, lengths) -> bytes:
    """Folds one content line at most next(lengths) octets per physical line, never inside a UTF-8 sequence.

    Varied lengths are used for attachment content: the stock etebase library stores content with repeated
    16-64 KiB chunks with wrong chunk indices (see README), and a file with repeated regions (zeros, logs) folded at a
    fixed width gives repeated chunks. Folding at irregular positions is valid iCalendar and unfolds to the same text.
    """
    data = line.encode("utf-8")
    if len(data) <= 75:
        return data  # short lines stay whole (Tasks.org reads PRODID from the raw first line)
    out = []
    start = 0
    first = True
    while start < len(data):
        n = next(lengths) - (0 if first else 1)
        end = min(start + max(n, 4), len(data))
        while end < len(data) and end > start + 1 and (data[end] & 0xC0) == 0x80:
            end -= 1
        out.append(data[start:end] if first else b" " + data[start:end])
        start = end
        first = False
    return b"\r\n".join(out) if out else b""


def serialize(lines: list[str], seed: int | None = None) -> bytes:
    lengths = fold_lengths(seed)
    return b"".join(fold(line, lengths) + CRLF for line in lines)


def unfold(text: str) -> list[str]:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"\n[ \t]", "", text)
    return [line for line in text.split("\n") if line]


@dataclass
class Prop:
    name: str
    params: dict[str, str]
    value: str
    raw: str

    def text(self) -> str:
        return unescape_text(self.value)


@dataclass
class Component:
    name: str
    props: list[Prop] = field(default_factory=list)
    children: list["Component"] = field(default_factory=list)

    def get(self, name: str) -> Prop | None:
        name = name.upper()
        return next((p for p in self.props if p.name == name), None)

    def all(self, name: str) -> list[Prop]:
        name = name.upper()
        return [p for p in self.props if p.name == name]

    def text(self, name: str) -> str | None:
        p = self.get(name)
        return p.text() if p else None

    def walk(self, name: str):
        if self.name == name.upper():
            yield self
        for child in self.children:
            yield from child.walk(name)


def _split_line(line: str) -> tuple[str, dict[str, str], str] | None:
    """NAME;P=V;Q="x:y":value -> (NAME, {P: V, Q: x:y}, value)."""
    in_quote = False
    parts = []
    start = 0
    for i, c in enumerate(line):
        if c == '"':
            in_quote = not in_quote
        elif not in_quote and c in ";:":
            parts.append(line[start:i])
            start = i + 1
            if c == ":":
                value = line[i + 1:]
                name = parts[0].upper()
                params = {}
                for p in parts[1:]:
                    k, _, v = p.partition("=")
                    params[k.upper()] = v[1:-1] if len(v) >= 2 and v[0] == v[-1] == '"' else v
                return name, params, value
    return None


def parse(data: bytes | str) -> Component:
    """Parses an iCalendar object into a tree; unknown lines are kept as properties. Raises ValueError if malformed."""
    text = data.decode("utf-8") if isinstance(data, bytes) else data
    root = Component("")
    stack = [root]
    for line in unfold(text):
        split = _split_line(line)
        if split is None:
            raise ValueError("not an iCalendar line")
        name, params, value = split
        if name == "BEGIN":
            comp = Component(value.upper())
            stack[-1].children.append(comp)
            stack.append(comp)
        elif name == "END":
            if len(stack) == 1 or stack[-1].name != value.upper():
                raise ValueError("unbalanced END:" + value)
            stack.pop()
        else:
            stack[-1].props.append(Prop(name, params, value, line))
    if len(stack) != 1:
        raise ValueError("missing END")
    return root


def normalized(data: bytes | str) -> list[str]:
    """The unfolded content lines, for comparing two objects regardless of folding."""
    text = data.decode("utf-8") if isinstance(data, bytes) else data
    return unfold(text)
