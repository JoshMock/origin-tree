"""FreeBMD adapter: civil registration index entries for England and Wales.

Driven by ``sources/uk/vital-records/freebmd.yaml``. The manifest carries the
form URL, the form fields, the hidden fields, the result table structure, the
row cap, the delay, and the user agent. Nothing here hardcodes a URL or a
field name.

IMPORTANT CHARACTER OF THIS SOURCE, and the adapter is honest about it: a
FreeBMD entry is an INDEX entry, not a certificate. It proves a registration
event happened for someone of that name in that district and quarter - it does
NOT prove it was your person, and it carries no parents, no exact date and no
place finer than the district. The adapter uses the lowest confidence the
schema allows (``inferred``) and makes the citation state exactly what the
index entry states. If the schema had room for a weaker confidence, this would
use it.

Scope, deliberately narrow: this finds INDEX ENTRIES matching a person's name.
An index entry is a claim about a registration event, not a claim the person
did anything. The adapter emits a ``page`` row per verified hit and a
``mentioned_in`` assertion linking the local person to the page. It does not
write ``person_link`` rows, because a name match is not an identity.

Access path: the FreeBMD website is a 1990s-style CGI form. The adapter
fetches the form page to obtain a session-specific token (the hidden ``v``
field), then POSTs the search form with the query parameters. The results are
server-rendered HTML tables. The adapter parses the table by its header row,
not by column position, so a column order change fails loudly instead of
silently writing the wrong district into the wrong field.

Politeness is a design requirement, not an afterthought: this site is run by
volunteers and asks not to be hammered. Sequential requests only, a delay
between them, a hard row cap per run, and a user agent that says what it is.
Exceeding the cap is reported, not silently truncated.

v0 behaviour worth knowing:

* The date window is the union of ``event_year +/- date_window_years`` for
  every known event date on the person, clamped to the person's recorded
  lifespan when birth and death dates are known. The window default lives in
  the manifest.
* The row cap is 50 per query, a polite limit for a volunteer-run site.
* The form requires a session token (``v``) and a database identifier (``db``)
  that are fetched from the form page before each search. A stale token is
  rejected by the server, so the adapter fetches a fresh one each time.
* The results table has section headers (e.g., "Births Mar1850") above each
  group of results. The adapter extracts the quarter and year from these
  headers and attaches them to every row in that group.
* A malformed page (missing table, missing header row, unexpected column
  order) raises rather than returning an empty list or silently miswriting
  fields. That is the whole point of parsing by header row.
"""

from __future__ import annotations

import http.client
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

import duckdb
import yaml

from .ingest import IngestResult, _assertion, _hash

USER_AGENT = (
    "origin-tree/0.1 (genealogy data layer; non-commercial research; contact: project maintainer)"
)

#: Pause between requests. This runs against a volunteer-run site, so a polite
#: delay is a design requirement, not an afterthought.
DEFAULT_DELAY_SECONDS = 2

#: Pause between retry attempts.
RETRY_PAUSE_SECONDS = 2

_YEAR_RE = re.compile(r"\b(\d{4})\b")
_WHITESPACE_RE = re.compile(r"\s+")


def load_manifest(path: str | Path) -> dict:
    """Read a source manifest. Raises if it is not a mapping."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} is not a source manifest (expected a mapping)")
    return data


def _extract_year(date_text: str | None) -> int | None:
    """First 4-digit year in the text. GEDCOM dates are free-form; this is enough for v0."""
    if not date_text:
        return None
    match = _YEAR_RE.search(date_text)
    return int(match.group(1)) if match else None


def date_window(
    person: dict,
    event_years: list[int],
    window_years: int = 2,
) -> tuple[int, int] | None:
    """Union of event-year +/- window_years, clamped to lifespan when known.

    Returns ``(start_year, end_year)`` inclusive, or ``None`` when there is no
    date signal at all.
    """
    if not event_years:
        return None
    start = min(event_years) - window_years
    end = max(event_years) + window_years
    birth_year = _extract_year(person.get("birth_date"))
    death_year = _extract_year(person.get("death_date"))
    if birth_year is not None:
        start = max(start, birth_year)
    if death_year is not None:
        end = min(end, death_year)
    if start > end:
        return None
    return start, end


def _default_window_years(manifest: dict) -> int:
    return int(manifest.get("search", {}).get("date_window_years", 2))


def _default_row_cap(manifest: dict) -> int:
    return int(manifest.get("search", {}).get("row_cap", 50))


def _default_timeout(manifest: dict) -> int:
    return int(manifest.get("search", {}).get("timeout_seconds", 30))


def _default_retries(manifest: dict) -> int:
    return int(manifest.get("search", {}).get("retries", 1))


def _default_delay(manifest: dict) -> int:
    return int(manifest.get("search", {}).get("delay_seconds", 2))


def _user_agent(manifest: dict) -> str:
    return manifest.get("search", {}).get("user_agent", USER_AGENT)


def _form_url(manifest: dict) -> str:
    return manifest.get("search", {}).get("form_url", "")


def _clean_name(name: str) -> str:
    """Strip GEDCOM surname markers (slashes) and collapse whitespace."""
    return " ".join(name.replace("/", " ").split())


def search_names(person: dict, conn: duckdb.DuckDBPyConnection | None = None) -> list[str]:
    """The name variants to search for.

    v0 searches for both the full name and a shorter form (first given +
    surname), because indexes often omitted middle names.
    """
    given, surname = None, None
    if conn is not None:
        person_id = person.get("person_id")
        if person_id:
            row = conn.execute(
                "SELECT given, surname FROM person_name WHERE person_id = ? ORDER BY name LIMIT 1",
                [person_id],
            ).fetchone()
            if row:
                given, surname = row[0], row[1]

    if given and surname:
        full_name = f"{given} {surname}"
        first_given = given.split()[0] if given.split() else given
        short_name = f"{first_given} {surname}"
        seen = set()
        result = []
        for name in [full_name, short_name]:
            if name not in seen:
                seen.add(name)
                result.append(name)
        return result

    name = _clean_name(person.get("canonical_name") or "")
    if not name:
        return []
    return [name]


def person_dates_from_db(conn: duckdb.DuckDBPyConnection, person_id: str) -> dict:
    """Read the person row; returns ``{person_id, canonical_name, birth_date, death_date}``."""
    row = conn.execute(
        "SELECT canonical_name, birth_date, death_date FROM person WHERE person_id = ?",
        [person_id],
    ).fetchone()
    if row is None:
        raise ValueError(f"no person with id {person_id}")
    return {
        "person_id": person_id,
        "canonical_name": row[0],
        "birth_date": row[1],
        "death_date": row[2],
    }


def event_years_from_db(conn: duckdb.DuckDBPyConnection, person_id: str) -> list[int]:
    """Every year mentioned in an event the person participates in."""
    rows = conn.execute(
        "SELECT e.date_start, e.date_end FROM event e "
        "JOIN participation pt ON pt.event_id = e.event_id "
        "WHERE pt.person_id = ?",
        [person_id],
    ).fetchall()
    years: set[int] = set()
    for date_start, date_end in rows:
        for text in (date_start, date_end):
            year = _extract_year(text)
            if year is not None:
                years.add(year)
    return sorted(years)


class _TableParser(HTMLParser):
    """Parse the FreeBMD results table.

    The FreeBMD HTML has a complex structure with nested tables. The target
    table contains:
    1. A header row with column names (e.g., "Surname", "First name(s)", etc.)
    2. Section header rows (e.g., "Births Mar1850")
    3. Data rows with the actual entries

    This parser finds the table with the expected column headers, then extracts
    all data rows from that table. Section headers are tracked to provide
    context for each data row (event type, quarter, year).

    The parser handles the FreeBMD HTML quirks:
    - <TD> tags without closing </TD> tags (valid HTML, browser auto-closes)
    - Nested tables (the target table is nested inside other tables)
    - Section headers in <TH> tags with COLSPAN
    """

    def __init__(self, expected_columns: list[str]) -> None:
        super().__init__()
        self.expected_columns = expected_columns
        self.in_target_table = False
        self.in_row = False
        self.in_cell = False
        self.current_row: list[str] = []
        self.current_cell: list[str] = []
        self.headers: list[str] = []
        self.rows: list[list[str]] = []
        self.section_headers: list[tuple[int, str]] = []
        self.row_count = 0
        self._row_is_header = False
        self._found_target_table = False
        self._table_depth_in_target = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag == "table":
            if self._found_target_table:
                self._table_depth_in_target += 1
            elif not self.in_target_table:
                # Start tracking this table.
                self.in_target_table = True
                self._table_depth_in_target = 1
        elif tag == "tr":
            # If we're already in a row, close it first (malformed HTML).
            if self.in_row:
                self._close_row()
            if self.in_target_table:
                self.in_row = True
                self.current_row = []
                self._row_is_header = False
        elif tag == "th" and self.in_row:
            # Close the previous cell if one is open.
            if self.in_cell:
                self.current_row.append("".join(self.current_cell).strip())
                self.current_cell = []
            self.in_cell = True
            self._row_is_header = True
            self.current_cell = []
        elif tag == "td" and self.in_row:
            # Close the previous cell if one is open.
            if self.in_cell:
                self.current_row.append("".join(self.current_cell).strip())
                self.current_cell = []
            self.in_cell = True
            self.current_cell = []

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "table":
            if self.in_target_table:
                self._table_depth_in_target -= 1
                if self._table_depth_in_target == 0:
                    # The target table has ended.
                    self.in_target_table = False
                    self._found_target_table = False
        elif tag == "tr" and self.in_row:
            self._close_row()
        elif tag in ("th", "td") and self.in_cell:
            self.in_cell = False
            self.current_row.append("".join(self.current_cell).strip())

    def handle_data(self, data: str) -> None:
        if self.in_cell:
            self.current_cell.append(data)

    def _close_row(self) -> None:
        """Close the current row, handling malformed HTML where </TR> is missing."""
        self.in_row = False
        # Close any open cell.
        if self.in_cell:
            self.current_row.append("".join(self.current_cell).strip())
            self.in_cell = False
            self.current_cell = []

        if self._row_is_header:
            # This is a header row. Check if it matches the expected columns.
            header_text = " ".join(self.current_row).strip()
            # Check if this is a section header (e.g., "Births Mar1850").
            if self._is_section_header(header_text):
                self.section_headers.append((self.row_count, header_text))
            elif not self._found_target_table and self._matches_expected_columns(self.current_row):
                self.headers = [cell.strip() for cell in self.current_row]
                self._found_target_table = True
        elif self._found_target_table and self.current_row:
            # This is a data row.
            self.rows.append([cell.strip() for cell in self.current_row])
            self.row_count += 1

    def _is_section_header(self, text: str) -> bool:
        """True when the header text looks like a section header."""
        return bool(re.match(r"(Births|Marriages|Deaths)\s+[A-Z][a-z]{2}\d{4}", text))

    def _matches_expected_columns(self, cells: list[str]) -> bool:
        """True when the cells match the expected column names."""
        if len(cells) != len(self.expected_columns):
            return False
        for cell, expected in zip(cells, self.expected_columns, strict=False):
            cell_clean = _WHITESPACE_RE.sub(" ", cell.strip()).lower()
            expected_clean = _WHITESPACE_RE.sub(" ", expected.strip()).lower()
            if cell_clean != expected_clean:
                return False
        return True


def parse_results_table(
    html: str, expected_columns: list[str]
) -> tuple[list[str], list[list[str]], list[tuple[int, str]]]:
    """Parse the results table from the HTML. Returns (headers, rows, section_headers).

    Raises ValueError when the table is missing, the header row does not match
    the expected columns, or the table is malformed. A malformed page must
    raise, not return an empty list.
    """
    parser = _TableParser(expected_columns)
    parser.feed(html)
    if not parser.headers:
        raise ValueError(
            f"results page has no table with the expected header row "
            f"(expected columns: {expected_columns}). "
            f"The page may be malformed or the column order may have changed."
        )
    return parser.headers, parser.rows, parser.section_headers


def _extract_section_info(section_text: str) -> tuple[str, str, int] | None:
    """Extract (event_type, quarter, year) from a section header (e.g., 'Births Mar1850')."""
    match = re.match(r"(Births|Marriages|Deaths)\s+([A-Z][a-z]{2})(\d{4})", section_text)
    if not match:
        return None
    return match.group(1), match.group(2), int(match.group(3))


def _rows_with_sections(
    rows: list[list[str]],
    headers: list[str],
    section_headers: list[tuple[int, str]],
) -> list[dict]:
    """Attach section info (event_type, quarter, year) to each row.

    Returns a list of dicts with keys from the headers plus 'event_type',
    'quarter', 'year'. A row that lacks a section header (because it appears
    before the first section header) is skipped rather than silently assigned
    wrong metadata.
    """
    # Build a mapping from row index to section info.
    section_map: dict[int, tuple[str, str, int]] = {}
    for row_idx, section_text in section_headers:
        info = _extract_section_info(section_text)
        if info:
            section_map[row_idx] = info

    # Assign section info to each row.
    result = []
    current_section: tuple[str, str, int] | None = None
    for i, row in enumerate(rows):
        if i in section_map:
            current_section = section_map[i]
        if current_section is None:
            # This row appears before the first section header. Skip it.
            continue
        event_type, quarter, year = current_section
        row_dict: dict[str, object] = dict(zip(headers, row, strict=False))
        row_dict["event_type"] = event_type
        row_dict["quarter"] = quarter
        row_dict["year"] = year
        result.append(row_dict)
    return result


def _fetch_html(url: str, data: bytes | None, headers: dict, timeout: int, retries: int) -> str:
    """Fetch HTML, retrying transport failures and giving up on the rest.

    Retried: timeouts, connection errors, truncated reads and 5xx. Not retried:
    a 4xx, because the request itself is wrong and repeating it changes
    nothing; nor a parse failure, because the bytes already arrived.
    """
    last_exc: Exception | None = None
    for attempt in range(1 + retries):
        if attempt:
            time.sleep(RETRY_PAUSE_SECONDS)
        try:
            request = urllib.request.Request(url, data=data, headers=headers)
            with urllib.request.urlopen(request, timeout=timeout) as response:
                body = response.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            if exc.code < 500:
                raise OSError(f"{url} returned HTTP {exc.code}") from exc
            last_exc = exc
            continue
        except (OSError, http.client.HTTPException) as exc:
            last_exc = exc
            continue
        return body
    raise OSError(f"failed to fetch {url} after {retries + 1} attempt(s): {last_exc}")


def _fetch_form_token(form_url: str, user_agent: str, timeout: int, retries: int) -> dict:
    """Fetch the form page and extract the hidden 'v' token and 'db' value.

    Returns a dict with keys 'v' and 'db'. Raises ValueError when the tokens
    are missing.
    """
    headers = {"User-Agent": user_agent}
    html = _fetch_html(form_url, None, headers, timeout, retries)
    # Extract the hidden fields.
    v_match = re.search(r'<input[^>]+name="v"[^>]+value="([^"]+)"', html)
    db_match = re.search(r'<input[^>]+name="db"[^>]+value="([^"]+)"', html)
    if not v_match or not db_match:
        raise ValueError(
            f"form page at {form_url} does not contain the expected hidden fields 'v' and 'db'. "
            f"The form structure may have changed."
        )
    return {"v": v_match.group(1), "db": db_match.group(1)}


def _build_form_data(
    manifest: dict,
    surname: str,
    given: str,
    year_start: int,
    year_end: int,
    token: dict,
) -> tuple[bytes, str]:
    """Build the multipart/form-data POST body from the manifest and the query terms.

    The manifest declares the form fields and their substitutions. The adapter
    builds the body manually rather than using urllib.parse.urlencode, because
    the form requires multipart/form-data (not application/x-www-form-urlencoded).
    """
    search_block = manifest.get("search", {})
    form_fields = search_block.get("form_fields", {})
    defaults = search_block.get("defaults", {})

    # Build the field values.
    fields: dict[str, str] = {}
    for field_name, template in form_fields.items():
        value = template
        value = value.replace("{surname}", surname)
        value = value.replace("{given}", given)
        value = value.replace("{year_start}", str(year_start))
        value = value.replace("{year_end}", str(year_end))
        value = value.replace("{event_type}", defaults.get("event_type", "Births"))
        fields[field_name] = value

    # Add the hidden fields from the token.
    fields["v"] = token["v"]
    fields["db"] = token["db"]
    fields["js"] = ""

    # Build the multipart body.
    boundary = "----origin-tree-boundary"
    lines = []
    for key, value in fields.items():
        lines.append(f"--{boundary}")
        lines.append(f'Content-Disposition: form-data; name="{key}"')
        lines.append("")
        lines.append(value)
    lines.append(f"--{boundary}--")
    lines.append("")
    body = "\r\n".join(lines)
    return body.encode("utf-8"), f"multipart/form-data; boundary={boundary}"


def _record_kind(manifest: dict) -> str:
    """The record table's record_kind value for this source, from the manifest.

    A FreeBMD hit is an index entry, not a certificate and not a transcript: it
    says a registration was recorded, and nothing about who the person was.
    """
    return manifest.get("schema", {}).get("record_kind", "civil_registration_index")


def _record_row(
    entry: dict, source_id: str, form_url: str, query_params: dict, record_kind: str
) -> dict:
    """Build a ``page`` row from one index entry.

    The page table in this worktree has columns: page_id, source_id, page_url,
    title, publication_date, snippet, image_url, resource_id. The adapter maps
    the index entry to these columns honestly: the title states what the index
    entry states, the publication_date is the quarter and year, and the
    resource_id is a stable key built from the entry's fields.
    """
    surname = entry.get("Surname", "")
    given = entry.get("First name(s)", "")
    district = entry.get("District", "")
    volume = entry.get("Vol", "")
    page = entry.get("Page", "")
    quarter = entry.get("quarter", "")
    year = entry.get("year", "")
    event_type = entry.get("event_type", "")

    # The title states exactly what the index entry states.
    title = f"{event_type} {quarter}{year}: {surname}, {given} - {district} {volume}/{page}"

    # The publication_date is the quarter and year.
    publication_date = f"{quarter}{year}"

    # The resource_id is a stable key built from the entry's fields.
    resource_id = f"{event_type}|{year}|{quarter}|{surname}|{given}|{district}|{volume}|{page}"

    # The page_url is the search URL that produced this result.
    page_url = form_url + "?" + urllib.parse.urlencode(query_params)

    return {
        "record_id": _hash("record", source_id, resource_id),
        "source_id": source_id,
        "record_kind": record_kind,
        "record_url": page_url,
        "title": title,
        "record_date": publication_date,
        "snippet": None,
        "image_url": None,
        "record_key": resource_id,
    }


def normalise(
    person: dict,
    manifest: dict,
    entries: list[dict],
    source_id: str | None = None,
    form_url: str = "",
    query_params: dict | None = None,
) -> IngestResult:
    """Turn verified index entries into canonical rows. No database access."""
    source = source_id or manifest.get("id", "freebmd")
    predicate = manifest.get("schema", {}).get("mention_predicate", "mentioned_in")
    confidence = manifest.get("schema", {}).get("confidence", "inferred")
    method = manifest.get("schema", {}).get("method", "freebmd_index_match")
    person_id = person["person_id"]

    result = IngestResult()
    record_kind = _record_kind(manifest)
    seen_ids: set[str] = set()
    for entry in entries:
        row = _record_row(entry, source, form_url, query_params or {}, record_kind)
        if row["record_id"] in seen_ids:
            continue
        seen_ids.add(row["record_id"])
        result.records.append(row)
        assertion = _assertion(
            person_id,
            predicate,
            row["record_id"],
            source,
            row["record_url"],
            method,
        )
        assertion["confidence"] = confidence
        result.assertions.append(assertion)
    return result


def ingest_person(
    conn: duckdb.DuckDBPyConnection,
    person_id: str,
    manifest_path: str | Path,
    timeout: int | None = None,
) -> IngestResult:
    """Fetch and normalise in one call. The CLI connects and inserts the rows.

    Sequential by design: the site is run by volunteers and asks not to be
    hammered. The caller owns the database connection so the same connection
    can insert the rows.
    """
    manifest = load_manifest(manifest_path)
    search_block = manifest.get("search", {})
    if not search_block:
        raise ValueError(f"{manifest_path} declares no search: block")

    person = person_dates_from_db(conn, person_id)
    event_years = event_years_from_db(conn, person_id)
    # A person row can carry birth and death dates with no event rows behind
    # them; those are date signals too. Ignoring them would refuse to search a
    # person whose dates we were given, and would say "no birth date" while
    # looking straight at one.
    for key in ("birth_date", "death_date"):
        year = _extract_year(person.get(key))
        if year is not None:
            event_years.append(year)
    window_years = int(search_block.get("date_window_years", 2))
    window = date_window(person, event_years, window_years)
    if window is None:
        # Say why nothing was searched. An empty result would otherwise read as
        # "FreeBMD has nothing for this person", which is a claim we have not
        # earned: no dated event means no query was ever made.
        result = IngestResult()
        result.skipped.append(
            {
                "reason": "no_dated_event",
                "detail": (
                    f"{person_id}: no event and no birth/death date carrying a year, so no date "
                    "window could be built and FreeBMD was NOT queried"
                ),
            }
        )
        return result

    row_cap = _default_row_cap(manifest)
    effective_timeout = timeout if timeout is not None else _default_timeout(manifest)
    retries = _default_retries(manifest)
    delay = _default_delay(manifest)
    user_agent = _user_agent(manifest)
    form_url = _form_url(manifest)
    if not form_url:
        raise ValueError("manifest declares no search.form_url")

    expected_columns = search_block.get("results", {}).get("columns", [])
    if not expected_columns:
        raise ValueError("manifest declares no search.results.columns")

    hits: list[dict] = []
    truncated = False
    for name in search_names(person, conn):
        # Split the name into surname and given.
        parts = name.split()
        if len(parts) < 2:
            surname = name
            given = ""
        else:
            surname = parts[-1]
            given = " ".join(parts[:-1])

        # Fetch the form token.
        token = _fetch_form_token(form_url, user_agent, effective_timeout, retries)

        # Build the form data.
        body, content_type = _build_form_data(manifest, surname, given, window[0], window[1], token)

        # Politeness: delay before the request.
        time.sleep(delay)

        # Submit the search.
        headers = {
            "User-Agent": user_agent,
            "Content-Type": content_type,
        }
        html = _fetch_html(form_url, body, headers, effective_timeout, retries)

        # Parse the results table.
        try:
            headers_list, rows, section_headers = parse_results_table(html, expected_columns)
        except ValueError:
            # A malformed page is a bug, not a reason to silently return no results.
            raise

        # Attach section info to each row.
        entries = _rows_with_sections(rows, headers_list, section_headers)

        # Apply row cap.
        if len(hits) + len(entries) > row_cap:
            entries = entries[: row_cap - len(hits)]
            truncated = True

        hits.extend(entries)

        if truncated:
            break

    result = normalise(person, manifest, hits, form_url=form_url, query_params={})
    if truncated:
        # Report the truncation. The caller can decide what to do.
        result.skipped.append({"reason": "row_cap_exceeded", "cap": row_cap, "hits": len(hits)})
    return result
