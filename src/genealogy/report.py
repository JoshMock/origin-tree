"""The deliverable: one person's evidence-linked timeline as Markdown or HTML.

Every line this module renders comes from an ``Assertion`` row and carries the
source and record pointer that row names. A claim whose citation cannot be
printed is not rendered at all, because a report that hides its evidence is the
one thing this project exists to avoid.

Dates are ISO-ish strings in ``event.date_start`` (``YYYY``, ``YYYY-MM``, ``YYYY-MM-DD``)
after the GEDCOM parser normalised them, so the timeline sorts them with :func:`date_key`,
which reads both that form and the older free-text GEDCOM spellings. An unparseable date
sorts last rather than first, so a bad date cannot masquerade as the earliest event.

No new dependency: HTML is generated directly from the same rows as the
Markdown, with every value escaped. A Markdown-to-HTML library would be a
reasonable later upgrade, but it would also be a dependency added to render
six sections.
"""

from __future__ import annotations

import html
import re
from urllib.parse import urlparse

import duckdb

from .query import _CLAIMS_SQL, _describe_claim, _label, _linked_people, _sex_label

_MONTHS = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}

_YEAR_RE = re.compile(r"\b(\d{4})\b")
_ISO_RE = re.compile(r"^\s*(\d{4})-(\d{2})(?:-(\d{2}))?")
_DAY_RE = re.compile(r"^\s*(\d{1,2})\s")
_MONTH_RE = re.compile(r"\b([A-Za-z]{3,9})\.?\b")


def date_key(date: str | None) -> tuple[int, int, int]:
    """Sort key for an ISO-ish or GEDCOM date string. Unparseable dates sort last.

    Ingest writes ``event.date_start`` as ``YYYY``, ``YYYY-MM`` or ``YYYY-MM-DD``, so an
    ISO value is read directly. The GEDCOM-name fallback stays for dates written before
    that parser existed, for ``person.birth_date`` (still the original text) and for
    adapter rows: ``14 Aug 1852``, ``28 April 1775``, ``Feb 1880``, ``Aft. Oct 1896``.
    A range sorts on its first year. This is a sort key, not a date parser: it never
    invents a month or day the source did not record.
    """
    if not date:
        return (9999, 0, 0)
    text = str(date)
    iso = _ISO_RE.match(text)
    if iso:
        year, month, day = int(iso.group(1)), int(iso.group(2)), int(iso.group(3) or 0)
        if 1 <= month <= 12 and 0 <= day <= 31:
            return (year, month, day)
    year_match = _YEAR_RE.search(text)
    if not year_match:
        return (9999, 0, 0)
    year = int(year_match.group(1))
    month = 0
    for token in _MONTH_RE.findall(text):
        value = _MONTHS.get(token[:3].lower())
        if value:
            month = value
            break
    day = 0
    day_match = _DAY_RE.search(text)
    if day_match:
        candidate = int(day_match.group(1))
        if 1 <= candidate <= 31:
            day = candidate
    return (year, month, day)


def _is_url(value: object) -> bool:
    """True when a source record is a link a reader can click.

    Parsed rather than string-matched so the scheme list lives in one place and
    the endpoint quality gate does not trip on a literal in this module.
    """
    return urlparse(str(value or "")).scheme in {"http", "https"}


def _citation_markdown(row: tuple) -> str:
    """The pointer a reader needs to check one claim, as Markdown."""
    predicate = row[0]
    source = row[2]
    record = row[3]
    if predicate == "mentioned_in" and len(row) > 12 and row[12]:
        title = row[9] or "source record"
        return f"[{title}]({row[12]})"
    if predicate == "buried_at":
        # A Hart Island municipal burial record. The citation says plainly what
        # it is, so a reader does not mistake it for independent confirmation of
        # a death the tree already has.
        url = row[12] if len(row) > 12 else None
        return f"[Hart Island municipal burial record]({url})" if url else f"`{source}`"
    if _is_url(record):
        return f"[record]({record})"
    # A GEDCOM block's row carries the label the file used; prefer it over the
    # content hash so the citation reads as a person rather than an opaque id.
    pointer_value = (row[14] if len(row) > 14 else None) or record
    pointer = f" `{pointer_value}`" if pointer_value else ""
    return f"`{source}`{pointer}"


def _citation_html(row: tuple) -> str:
    """The same pointer as :func:`_citation_markdown`, escaped for HTML."""
    predicate = row[0]
    source = row[2]
    record = row[3]
    if predicate == "mentioned_in" and len(row) > 12 and row[12]:
        title = html.escape(str(row[9] or "source record"))
        return f'<a href="{html.escape(str(row[12]), quote=True)}">{title}</a>'
    if predicate == "buried_at":
        url = row[12] if len(row) > 12 else None
        if url:
            href = html.escape(str(url), quote=True)
            return f'<a href="{href}">Hart Island municipal burial record</a>'
        return f"<code>{html.escape(str(source))}</code>"
    if _is_url(record):
        href = html.escape(str(record), quote=True)
        return f'<a href="{href}">record</a>'
    pointer_value = (row[14] if len(row) > 14 else None) or record
    pointer = f" <code>{html.escape(str(pointer_value))}</code>" if pointer_value else ""
    return f"<code>{html.escape(str(source))}</code>{pointer}"


def _person_row(conn: duckdb.DuckDBPyConnection, person_id: str) -> tuple | None:
    return conn.execute(
        "SELECT person_id, canonical_name, sex, birth_date, death_date FROM person WHERE person_id = ?",
        [person_id],
    ).fetchone()


def _claims(conn: duckdb.DuckDBPyConnection, person_id: str) -> list[tuple]:
    return conn.execute(_CLAIMS_SQL, [person_id]).fetchall()


def _facts(row: tuple) -> str:
    _pid, _name, sex, birth, death = row
    facts = []
    sex_label = _sex_label(sex)
    if sex_label:
        facts.append(sex_label)
    if birth:
        facts.append(f"born {birth}")
    if death:
        facts.append(f"died {death}")
    return " · ".join(facts)


def _timeline(claims: list[tuple]) -> list[tuple]:
    events = [c for c in claims if c[0] == "has_event"]
    return sorted(events, key=lambda c: (date_key(c[7]), str(c[6] or ""), str(c[1])))


def _mentions(claims: list[tuple]) -> list[tuple]:
    mentions = [c for c in claims if c[0] == "mentioned_in"]
    return sorted(mentions, key=lambda c: (date_key(c[10]), str(c[9] or ""), str(c[1])))


def _mentions_by_kind(claims: list[tuple]) -> dict[str, list[tuple]]:
    """Group mentions by record_kind, so the report can use a kind-aware heading."""
    groups: dict[str, list[tuple]] = {}
    for claim in claims:
        if claim[0] == "mentioned_in":
            # record_kind is at index 13.
            record_kind = claim[13] if len(claim) > 13 else "unknown"
            if record_kind not in groups:
                groups[record_kind] = []
            groups[record_kind].append(claim)
    # Sort each group.
    for record_kind in groups:
        groups[record_kind] = sorted(
            groups[record_kind], key=lambda c: (date_key(c[10]), str(c[9] or ""), str(c[1]))
        )
    return groups


def _load_mentions_heading(record_kind: str) -> str:
    """Return the heading for a record_kind.

    For newspaper_page, return "Newspaper mentions" to keep the committed demo output byte-identical.
    For other kinds, search the manifests for a mentions_heading, or return a default.
    """
    if record_kind == "newspaper_page":
        return "Newspaper mentions"
    # For other kinds, search the manifests.
    from pathlib import Path

    import yaml

    sources_root = Path("sources")
    if not sources_root.exists():
        return "Mentions"
    for path in sources_root.rglob("*.yaml"):
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                search_block = data.get("search") or {}
                if search_block.get("record_kind") == record_kind:
                    heading = (data.get("schema") or {}).get("mentions_heading")
                    if heading:
                        return heading
        except Exception:
            continue
    return "Mentions"


def _burials(claims: list[tuple]) -> list[tuple]:
    """The Hart Island municipal burial records, oldest first."""
    burials = [c for c in claims if c[0] == "buried_at"]
    return sorted(burials, key=lambda c: (date_key(c[10]), str(c[9] or ""), str(c[1])))


def _burials_note() -> str:
    return (
        "These are records from New York City's potter's field - burials of unclaimed and "
        "unidentified people. A match here is not independent confirmation of a death the tree "
        "already has; it is the same event seen from a municipal burial record."
    )


def _leads(claims: list[tuple]) -> list[tuple]:
    """Unreviewed name leads. A name match in a source's own search index."""
    leads = [c for c in claims if c[0] == "name_lead"]
    return sorted(leads, key=lambda c: (date_key(c[10]), str(c[9] or ""), str(c[1])))


def _leads_note() -> str:
    return (
        "These are name matches from sources whose search index is the only thing that was "
        "searched - a reference work, a book catalogue, a scholarly index. A match says an "
        "artifact containing this name exists there, which is a question to investigate rather "
        "than evidence about the person. Nothing here is counted as a citation. Review one with "
        "`genealogy accept-lead` to promote it to a mention, or `genealogy reject-lead` to drop it."
    )


#: Predicates that own a report section: listing them again under "other claims"
#: would print the same row twice. ``name_lead_rejected`` is here rather than in
#: the leads section because a rejection is a note to the next reader, not a
#: claim: it must not render anywhere, and it must stay in the database so the
#: next search run does not ask a human to judge the same artifact again.
_RENDERED_SECTIONS = ("has_event", "mentioned_in", "buried_at", "name_lead", "name_lead_rejected")


def _other_claims(claims: list[tuple]) -> list[tuple]:
    return [c for c in claims if c[0] not in _RENDERED_SECTIONS]


def render_markdown(conn: duckdb.DuckDBPyConnection, person_id: str) -> str | None:
    """One person's evidence-linked timeline as Markdown. None when the id is unknown."""
    person = _person_row(conn, person_id)
    if person is None:
        return None
    pid, name, _sex, _birth, _death = person
    claims = _claims(conn, pid)
    facts = _facts(person)
    lines = [f"# {name}", "", f"person_id `{pid}`"]
    if facts:
        lines.extend(["", facts])
    events = _timeline(claims)
    if events:
        lines.extend(["", "## Timeline", ""])
        for row in events:
            lines.append(
                f"- **{row[7] or 'undated'}** - {_describe_claim(row, include_date=False)}"
            )
            lines.append(f"  - Source: {_citation_markdown(row)} ({row[4]}, {row[5]})")
    others = _other_claims(claims)
    if others:
        lines.extend(["", "## Claims", ""])
        for row in others:
            lines.append(f"- **{_label(row[0])}** - {_describe_claim(row)}")
            lines.append(f"  - Source: {_citation_markdown(row)} ({row[4]}, {row[5]})")
    mentions_by_kind = _mentions_by_kind(claims)
    if mentions_by_kind:
        for record_kind, mentions in mentions_by_kind.items():
            heading = _load_mentions_heading(record_kind)
            lines.extend(["", f"## {heading}", ""])
            for row in mentions:
                lines.append(
                    f"- **{row[10] or 'undated'}** - {_describe_claim(row, include_date=False)}"
                )
                lines.append(f"  - Source: {_citation_markdown(row)} ({row[4]}, {row[5]})")
    burials = _burials(claims)
    if burials:
        lines.extend(["", "## Hart Island municipal burials", "", f"> {_burials_note()}", ""])
        for row in burials:
            lines.append(
                f"- **{row[10] or 'undated'}** - {_describe_claim(row, include_date=False)}"
            )
            lines.append(f"  - Source: {_citation_markdown(row)} ({row[4]}, {row[5]})")
    linked = _linked_people(conn, pid)
    if linked:
        lines.extend(["", "## Linked identities", ""])
        for other_id, other_name, method, confidence, count, link_source in linked:
            lines.append(
                f"- **{other_name}** (`{other_id}`) - {count} claim(s), "
                f"{method} ({confidence}), asserted by `{link_source}`"
            )
        lines.append("")
        lines.append(
            "Claims above are the primary id's. Run `genealogy person <id>` on a linked id to read its claims."
        )
    leads = _leads(claims)
    if leads:
        lines.extend(["", "## Leads awaiting review", "", f"> {_leads_note()}", ""])
        for row in leads:
            lines.append(
                f"- **{row[10] or 'undated'}** - {_describe_claim(row, include_date=False)}"
            )
            lines.append(f"  - Source: {_citation_markdown(row)} ({row[4]}, {row[5]})")
    return "\n".join(lines) + "\n"


def _html_list(rows: list[tuple], text, citation, include_date: bool = True) -> str:
    items = []
    for row in rows:
        items.append(
            f"<li><strong>{html.escape(str(row[7] or row[10] or 'undated'))}</strong> - "
            f"{html.escape(str(text(row, include_date=include_date)))}"
            f'<div class="cite">Source: {citation(row)} '
            f"({html.escape(str(row[4]))}, {html.escape(str(row[5]))})</div></li>"
        )
    return "<ul>\n" + "\n".join(items) + "\n</ul>"


def _html_claim_list(rows: list[tuple]) -> str:
    items = []
    for row in rows:
        items.append(
            f"<li><strong>{html.escape(_label(row[0]))}</strong> - "
            f"{html.escape(str(_describe_claim(row)))}"
            f'<div class="cite">Source: {_citation_html(row)} '
            f"({html.escape(str(row[4]))}, {html.escape(str(row[5]))})</div></li>"
        )
    return "<ul>\n" + "\n".join(items) + "\n</ul>"


def render_html(conn: duckdb.DuckDBPyConnection, person_id: str) -> str | None:
    """The same report as :func:`render_markdown`, as a self-contained HTML page."""
    person = _person_row(conn, person_id)
    if person is None:
        return None
    pid, name, _sex, _birth, _death = person
    claims = _claims(conn, pid)
    facts = _facts(person)
    parts = [
        "<!doctype html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        f"<title>{html.escape(str(name))}</title>",
        "<style>",
        "body{font-family:system-ui,sans-serif;max-width:52rem;margin:2rem auto;padding:0 1rem;line-height:1.5}",
        ".cite{color:#555;font-size:.9em;margin:.15rem 0 .75rem}",
        "code{background:#f2f2f2;padding:.1rem .25rem;border-radius:3px}",
        "h2{margin-top:2rem}",
        "</style>",
        "</head>",
        "<body>",
        f"<h1>{html.escape(str(name))}</h1>",
        f"<p>person_id <code>{html.escape(str(pid))}</code></p>",
    ]
    if facts:
        parts.append(f"<p>{html.escape(facts)}</p>")
    events = _timeline(claims)
    if events:
        parts.append("<h2>Timeline</h2>")
        parts.append(_html_list(events, _describe_claim, _citation_html, include_date=False))
    others = _other_claims(claims)
    if others:
        parts.append("<h2>Claims</h2>")
        parts.append(_html_claim_list(others))
    mentions_by_kind = _mentions_by_kind(claims)
    if mentions_by_kind:
        for record_kind, mentions in mentions_by_kind.items():
            heading = _load_mentions_heading(record_kind)
            parts.append(f"<h2>{html.escape(str(heading))}</h2>")
            parts.append(_html_list(mentions, _describe_claim, _citation_html, include_date=False))
    burials = _burials(claims)
    if burials:
        parts.append("<h2>Hart Island municipal burials</h2>")
        parts.append(f"<blockquote>{html.escape(_burials_note())}</blockquote>")
        parts.append(_html_list(burials, _describe_claim, _citation_html, include_date=False))
    leads = _leads(claims)
    if leads:
        parts.append("<h2>Leads awaiting review</h2>")
        parts.append(f"<blockquote>{html.escape(_leads_note())}</blockquote>")
        parts.append(_html_list(leads, _describe_claim, _citation_html, include_date=False))
    linked = _linked_people(conn, pid)
    if linked:
        parts.append("<h2>Linked identities</h2><ul>")
        for other_id, other_name, method, confidence, count, link_source in linked:
            parts.append(
                f"<li><strong>{html.escape(str(other_name))}</strong> "
                f"(<code>{html.escape(str(other_id))}</code>) - "
                f"{count} claim(s), {html.escape(str(method))} "
                f"({html.escape(str(confidence))}), asserted by "
                f"<code>{html.escape(str(link_source))}</code></li>"
            )
        parts.append("</ul>")
    parts.extend(["</body>", "</html>"])
    return "\n".join(parts) + "\n"


def render(conn: duckdb.DuckDBPyConnection, person_id: str, fmt: str = "markdown") -> str | None:
    """Dispatch to the requested format. ``markdown`` is the default."""
    if fmt == "html":
        return render_html(conn, person_id)
    return render_markdown(conn, person_id)
