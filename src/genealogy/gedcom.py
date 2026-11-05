"""GEDCOM 5.5.1 parsing: lines in, a tree of records out.

GEDCOM is a flat format with an implied hierarchy — the leading level number says how deep a line
sits. Parsing is therefore two mechanical steps: split each line into (level, tag, value), then nest
by level. Nothing here interprets a tag; interpretation belongs in :mod:`genealogy.ingest`.

Deliberately tolerant. A malformed line is an error; an unknown tag is not. The spike's worst bug was
silently dropping `EVEN` records because the loader only knew a fixed tag list, so this layer must
hand every tag through untouched and let the layer above decide what it means.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

#: A GEDCOM pointer value like ``@I1@``.
XREF = "@"


@dataclass
class Line:
    """One GEDCOM line, before nesting."""

    number: int
    level: int
    tag: str
    value: str = ""
    xref: str | None = None
    #: The line exactly as the file wrote it. Kept so a whole record can be
    #: reconstructed into its source text without re-reading the file.
    raw: str = ""

    @property
    def pointer(self) -> str | None:
        """The cross-reference id when the value is a pointer, else None."""
        value = self.value.strip()
        if value.startswith("@") and value.endswith("@") and len(value) > 2:
            return value
        return None


@dataclass
class Node:
    """A line plus its children — one record when ``level == 0``."""

    line: Line
    children: list[Node] = field(default_factory=list)

    @property
    def tag(self) -> str:
        return self.line.tag

    @property
    def value(self) -> str:
        return self.line.value

    def child(self, tag: str) -> Node | None:
        """First direct child with this tag."""
        for node in self.children:
            if node.tag == tag:
                return node
        return None

    def all_children(self, tag: str) -> list[Node]:
        return [node for node in self.children if node.tag == tag]

    def walk(self):
        """Yield this node and every descendant, depth first."""
        yield self
        for node in self.children:
            yield from node.walk()

    @property
    def text(self) -> str:
        """The record's raw GEDCOM lines, in file order.

        Reconstructed from the parsed tree rather than sliced out of the file,
        so it survives a change of line endings and always matches the nodes
        the ingest layer actually read. A record with no children is its own
        single line.
        """
        return "\n".join(node.line.raw for node in self.walk())


def _parse_line(number: int, raw: str) -> Line | None:
    text = raw.rstrip("\r\n")
    if not text.strip():
        return None
    parts = text.split(" ", 2)
    try:
        level = int(parts[0])
    except ValueError as exc:
        raise ValueError(f"line {number}: expected a level number, got {text!r}") from exc

    xref: str | None = None
    if len(parts) > 1 and parts[1].startswith(XREF) and parts[1].endswith(XREF):
        xref = parts[1]
        tag = parts[2].split(" ", 1)[0] if len(parts) > 2 else ""
        value = parts[2].split(" ", 1)[1] if len(parts) > 2 and " " in parts[2] else ""
    else:
        tag = parts[1] if len(parts) > 1 else ""
        value = parts[2] if len(parts) > 2 else ""
    if not tag:
        raise ValueError(f"line {number}: missing tag in {text!r}")
    return Line(number=number, level=level, tag=tag, value=value, xref=xref, raw=text)


def parse(path: str | Path) -> list[Node]:
    """Parse a GEDCOM file into level-0 records with nested children."""
    roots: list[Node] = []
    stack: list[Node] = []
    for number, raw in enumerate(Path(path).read_text(encoding="utf-8-sig").splitlines(), start=1):
        line = _parse_line(number, raw)
        if line is None:
            continue
        node = Node(line=line)
        if line.level == 0:
            roots.append(node)
            stack = [node]
            continue
        # Pop until the stack top is the parent level.
        while stack and stack[-1].line.level >= line.level:
            stack.pop()
        if not stack:
            raise ValueError(f"line {number}: level {line.level} has no parent")
        stack[-1].children.append(node)
        stack.append(node)
    return roots


def records(path: str | Path, tag: str | None = None) -> list[Node]:
    """Level-0 records, optionally filtered by tag (INDI, FAM, ...)."""
    return [r for r in parse(path) if tag is None or r.tag == tag]
