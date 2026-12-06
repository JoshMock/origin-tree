"""Browse the source catalog in a local web UI.

The catalog is one YAML manifest per source. Reading them one at a time with ``cat``
answers "what does this source offer" badly: nothing groups them by country, shows which
ones need work, or lets a person see a source's own words beside its neighbours. This
module turns the manifests into a small site served on localhost.

Four pages, one per question a person arrives with:

* the index lists every source and groups it by country of filing;
* a source page gathers everything one manifest says, including its declared table shape,
  and offers a live sample for the sources the generic search engine can query;
* a map places each source at the country (or US state) its coverage names;
* a work list names the sources that need a licence read, an endpoint, an adapter or a
  fixed URL, each with a button that opens a pre-filled issue on the repository.

The site reads manifests and, only for a preview request, the network. Nothing is written.
The server is the standard library's; no dataset is vendored and no third-party service is
contacted to render a page.
"""

from __future__ import annotations

import html
import re
import tomllib
import urllib.parse
from collections import Counter
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar

import yaml

from .backlog import adapter_coverage, load_probe_index
from .manifest import urls_of

#: Directory code to (label, latitude, longitude). The coordinates place a marker; they
#: are not claims about where records were created. A source's directory is its primary
#: filing, and a coverage string that names another country adds a marker for that too.
COUNTRIES: dict[str, tuple[str, float, float]] = {
    "ar": ("Argentina", -34.0, -64.0),
    "at": ("Austria", 47.5, 14.5),
    "au": ("Australia", -25.0, 134.0),
    "be": ("Belgium", 50.5, 4.5),
    "br": ("Brazil", -10.0, -53.0),
    "by": ("Belarus", 53.7, 27.9),
    "ca": ("Canada", 56.1, -106.3),
    "ch": ("Switzerland", 46.8, 8.2),
    "de": ("Germany", 51.2, 10.4),
    "dk": ("Denmark", 56.0, 10.0),
    "es": ("Spain", 40.5, -3.7),
    "eu": ("Europe", 50.0, 15.0),
    "fr": ("France", 46.6, 2.5),
    "ie": ("Ireland", 53.4, -8.2),
    "it": ("Italy", 41.9, 12.6),
    "lt": ("Lithuania", 55.2, 23.9),
    "lu": ("Luxembourg", 49.8, 6.1),
    "mx": ("Mexico", 23.6, -102.6),
    "nl": ("Netherlands", 52.1, 5.3),
    "no": ("Norway", 60.5, 8.5),
    "nz": ("New Zealand", -41.0, 174.9),
    "ph": ("Philippines", 12.9, 121.8),
    "pl": ("Poland", 51.9, 19.1),
    "rs": ("Serbia", 44.0, 21.0),
    "si": ("Slovenia", 46.2, 14.8),
    "ua": ("Ukraine", 48.4, 31.2),
    "uk": ("United Kingdom", 54.0, -2.0),
    "us": ("United States", 39.8, -98.6),
}

#: Lowercased names found in ``coverage.places`` to the country they name. The directory
#: code is not consulted here: this is what the source itself says it covers.
COUNTRY_NAMES: dict[str, str] = {name.lower(): code for code, (name, _, _) in COUNTRIES.items()}
COUNTRY_NAMES.update(
    {
        "usa": "us",
        "u.s.": "us",
        "u.s.a.": "us",
        "great britain": "uk",
        "scotland": "uk",
        "england": "uk",
        "wales": "uk",
        "northern ireland": "uk",
    }
)

#: A coverage string that says the source is not tied to a place. A national source that
#: adds "some international records" is not worldwide, so that qualifier is deliberately
#: absent; only a claim of worldwide or global coverage moves a source off the map.
WORLDWIDE = re.compile(r"\b(worldwide|global)\b", re.I)

#: US state names to (latitude, longitude), read only from ``coverage.places`` of a source
#: filed under ``us``. A state marker is finer than the country and is what "states" means.
STATES: dict[str, tuple[float, float]] = {
    "Alabama": (32.8, -86.8),
    "Alaska": (63.6, -152.4),
    "Arizona": (34.3, -111.7),
    "Arkansas": (34.8, -92.2),
    "California": (37.2, -119.5),
    "Colorado": (39.0, -105.5),
    "Connecticut": (41.6, -72.7),
    "Delaware": (39.0, -75.5),
    "Florida": (28.6, -82.4),
    "Georgia": (32.6, -83.4),
    "Hawaii": (20.3, -156.4),
    "Idaho": (44.1, -114.6),
    "Illinois": (40.0, -89.2),
    "Indiana": (39.9, -86.3),
    "Iowa": (42.0, -93.5),
    "Kansas": (38.5, -98.4),
    "Kentucky": (37.5, -85.3),
    "Louisiana": (31.0, -92.0),
    "Maine": (45.4, -69.0),
    "Maryland": (39.0, -76.8),
    "Massachusetts": (42.3, -71.8),
    "Michigan": (44.3, -85.4),
    "Minnesota": (46.3, -94.3),
    "Mississippi": (32.7, -89.7),
    "Missouri": (38.4, -92.5),
    "Montana": (47.0, -109.6),
    "Nebraska": (41.5, -99.8),
    "Nevada": (39.3, -116.6),
    "New Hampshire": (43.7, -71.6),
    "New Jersey": (40.2, -74.7),
    "New Mexico": (34.4, -106.1),
    "New York": (42.9, -75.5),
    "North Carolina": (35.5, -79.4),
    "North Dakota": (47.4, -100.5),
    "Ohio": (40.3, -82.8),
    "Oklahoma": (35.6, -97.5),
    "Oregon": (43.9, -120.6),
    "Pennsylvania": (40.9, -77.8),
    "Rhode Island": (41.7, -71.6),
    "South Carolina": (33.9, -80.9),
    "South Dakota": (44.4, -100.2),
    "Tennessee": (35.8, -86.4),
    "Texas": (31.5, -99.3),
    "Utah": (39.3, -111.7),
    "Vermont": (44.1, -72.7),
    "Virginia": (37.5, -78.9),
    "Washington": (47.4, -120.5),
    "West Virginia": (38.6, -80.6),
    "Wisconsin": (44.6, -89.7),
    "Wyoming": (43.0, -107.6),
}

#: SVG canvas for the equirectangular map. Longitude maps to x, latitude to y.
MAP_WIDTH = 720
MAP_HEIGHT = 330

#: Licences a source cannot be ingested under until a person has read the terms.
BLOCKING_LICENCES = {"restricted", "needs-check", "unknown", "missing"}


@dataclass(frozen=True)
class Source:
    """One manifest, reduced to the facts a browser groups, filters and links on.

    ``text`` is the file as written, so a page shows the manifest's own words and comments
    rather than a re-dump. ``search_url`` is the endpoint the generic engine queries; it is
    empty when the search block is a form (FreeBMD), which only an adapter can read.
    """

    id: str
    title: str
    path: str
    text: str
    country: str
    kind: str
    provider: str
    method: str
    auth: str
    licence: str
    licence_url: str
    licence_note: str
    places: str
    dates: str
    entities: tuple[str, ...]
    urls: tuple[dict, ...]
    has_search: bool
    search_url: str
    adapter: str | None
    error: str | None
    raw: dict


@dataclass(frozen=True)
class Point:
    """One marker on the coverage map: a country or US state and how many sources name it."""

    key: str
    label: str
    lat: float
    lon: float
    count: int


@dataclass(frozen=True)
class Problem:
    """A source that needs a person's attention, with the fix and an issue to open."""

    source_id: str
    title: str
    path: str
    kind: str
    summary: str
    fix: str
    issue_url: str | None


def _relative(path: Path, root: Path) -> str:
    """The manifest path as ``sources/...`` where the layout allows it, else the bare path."""
    try:
        return path.resolve().relative_to(root.resolve().parent).as_posix()
    except ValueError:
        return path.as_posix()


def _unreadable_source(path: Path, rel: str, country: str, text: str, error: str) -> Source:
    """A Source carrying the reason its manifest could not be read or understood.

    It has no facts to group by, but it still gets a page: showing the broken manifest is
    what a person needs to fix it.
    """
    return Source(
        id=path.stem,
        title=path.stem,
        path=rel,
        text=text,
        country=country,
        kind="",
        provider="",
        method="",
        auth="",
        licence="missing",
        licence_url="",
        licence_note="",
        places="",
        dates="",
        entities=(),
        urls=(),
        has_search=False,
        search_url="",
        adapter=None,
        error=error,
        raw={},
    )


def load_sources(
    sources_root: Path | str, adapter_map: dict[str, str] | None = None
) -> list[Source]:
    """Read every manifest under ``sources_root`` into a :class:`Source`.

    A manifest that does not parse, or is not a mapping, becomes a Source carrying the
    error rather than raising: the browser's job is to show the broken entry, and a
    catalogue with one bad file should still open. ``adapter_map`` maps a resolved manifest
    path to the module that ingests it; it is derived by scanning the modules when omitted.
    """
    root = Path(sources_root)
    if adapter_map is None:
        adapter_map = adapter_coverage(root, Path(__file__).parent)

    sources: list[Source] = []
    for path in sorted(root.rglob("*.yaml")):
        rel = _relative(path, root)
        parts = path.relative_to(root).parts
        country = parts[0] if len(parts) > 1 else ""
        text = ""
        try:
            text = path.read_text(encoding="utf-8")
            raw = yaml.safe_load(text)
        except Exception as exc:
            sources.append(
                _unreadable_source(path, rel, country, text, f"{type(exc).__name__}: {exc}")
            )
            continue
        sources.append(_build_source(path, rel, country, text, raw, adapter_map))
    return sources


def _build_source(
    path: Path, rel: str, country: str, text: str, raw: object, adapter_map: dict[str, str]
) -> Source:
    """Turn one parsed manifest into a Source, keeping a malformed URL list as an error."""
    if not isinstance(raw, dict):
        return _unreadable_source(path, rel, country, text, "manifest is not a mapping")

    acquisition = raw.get("acquisition") or {}
    coverage = raw.get("coverage") or {}
    licence = raw.get("licence") or {}
    search = raw.get("search") or {}
    entities = coverage.get("entities") or []
    if not isinstance(entities, list):
        entities = [entities]

    error: str | None = None
    try:
        urls = tuple(urls_of(raw))
    except ValueError as exc:
        urls = ()
        error = f"acquisition.urls: {exc}"

    return Source(
        id=str(raw.get("id") or path.stem),
        title=str(raw.get("title") or path.stem),
        path=rel,
        text=text,
        country=country,
        kind=str(raw.get("kind") or ""),
        provider=str(raw.get("provider") or ""),
        method=str(acquisition.get("method") or ""),
        auth=str(acquisition.get("auth") or ""),
        licence=str(licence.get("status") or "missing"),
        licence_url=str(licence.get("url") or ""),
        licence_note=" ".join(str(licence.get("note") or "").split()),
        places=" ".join(str(coverage.get("places") or "").split()),
        dates=str(coverage.get("dates") or ""),
        entities=tuple(str(entity) for entity in entities),
        urls=urls,
        has_search=bool(search),
        search_url=str(search.get("url") or ""),
        adapter=adapter_map.get(str(path.resolve())),
        error=error,
        raw=raw,
    )


def repo_url(project_root: Path | str | None = None) -> str | None:
    """The repository's web URL, read from ``[project.urls]`` in pyproject.toml.

    Read rather than written into a module because a source endpoint belongs in a manifest
    and a project URL belongs in project metadata; neither belongs in code. No URL means no
    issue button, which is honest when the repo is unknown.
    """
    root = Path(project_root) if project_root is not None else Path.cwd()
    pyproject = root / "pyproject.toml"
    if not pyproject.exists():
        return None
    try:
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, OSError):
        return None
    urls = (data.get("project") or {}).get("urls") or {}
    value = urls.get("Repository")
    return str(value).rstrip("/") if value else None


def _region_keys(source: Source) -> set[str]:
    """The map keys a source belongs at: the places its coverage names, then its directory.

    Every country name in ``coverage.places`` is read, and a US source that names a state is
    placed at the state rather than at the whole country. A worldwide claim is the fallback
    when no place is named: a source that says "worldwide, strongest in Germany" is pinned
    to Germany, because that is the place the reader is looking for. A source that names no
    place and is filed outside any country is ``unmapped``: it stays off both the map and
    the worldwide list, because the catalog never claimed it was global.
    """
    places = source.places.lower()
    keys: set[str] = set()
    for name, code in COUNTRY_NAMES.items():
        # Not ``\b`` after the name: "u.s." ends in a dot, and no word boundary can
        # follow a non-word character, so those keys were silently unreachable.
        if re.search(rf"\b{re.escape(name)}(?![a-z])", places):
            keys.add(code)
    if source.country == "us":
        for name in STATES:
            if re.search(rf"\b{re.escape(name.lower())}\b", places):
                keys.add(f"us:{name}")
        if any(key.startswith("us:") for key in keys):
            # A state marker already says United States; two markers would double-count.
            keys.discard("us")
    if keys:
        return keys
    if WORLDWIDE.search(places):
        return {"worldwide"}
    return {source.country if source.country in COUNTRIES else "unmapped"}


def coverage_points(sources: list[Source]) -> tuple[list[Point], list[Source], list[Source]]:
    """Return (map markers, worldwide sources, unmapped sources).

    An unmapped source is one whose coverage names no place the map knows and which never
    claims world coverage - its own words are shown on the page instead of a made-up pin.
    """
    counts: Counter[str] = Counter()
    worldwide: list[Source] = []
    unmapped: list[Source] = []
    for source in sources:
        keys = _region_keys(source)
        if keys == {"worldwide"}:
            worldwide.append(source)
            continue
        if keys == {"unmapped"}:
            unmapped.append(source)
            continue
        for key in keys:
            counts[key] += 1

    points: list[Point] = []
    for key, count in counts.items():
        if key.startswith("us:"):
            label = key.split(":", 1)[1]
            lat, lon = STATES[label]
        else:
            label, lat, lon = COUNTRIES[key]
        points.append(Point(key=key, label=label, lat=lat, lon=lon, count=count))
    points.sort(key=lambda point: (-point.count, point.label))
    return points, worldwide, unmapped


def attention(
    sources: list[Source],
    probe: dict[str, dict] | None = None,
    repo: str | None = None,
) -> list[Problem]:
    """The work list, in the order a person should look: broken, licence, endpoint, adapter, probe.

    Each entry names the source's own facts and the fix, never a number: the browser lists
    what needs a human, and a human decides the rest.
    """
    probe = probe or {}
    problems: list[Problem] = []
    for source in sources:
        if source.error:
            problems.append(
                _problem(
                    source,
                    "broken",
                    f"the manifest could not be read: {source.error}",
                    "Repair the manifest so it parses and declares an id.",
                    repo,
                )
            )
            continue
        if source.licence in BLOCKING_LICENCES:
            where = f" at {source.licence_url}" if source.licence_url else ""
            problems.append(
                _problem(
                    source,
                    "licence",
                    f"licence.status is {source.licence!r}{where}",
                    "Read the terms and update licence.status and licence.note with what "
                    "they say, or record why the source cannot be used.",
                    repo,
                )
            )
        if not source.urls:
            problems.append(
                _problem(
                    source,
                    "endpoint",
                    "declares no acquisition URL, so the nightly probe cannot check it",
                    "Add the endpoint that serves the records, or explain in "
                    "acquisition.note why nothing is checkable.",
                    repo,
                )
            )
        if _needs_adapter(source):
            problems.append(
                _problem(
                    source,
                    "adapter",
                    f"declares method {source.method!r} but no adapter and no search block "
                    "reads it",
                    "Write an adapter or add a search block; `genealogy backlog` ranks the work.",
                    repo,
                )
            )
        entry = probe.get(source.id)
        if entry and str(entry.get("freshness")) == "failed":
            problems.append(
                _problem(
                    source,
                    "probe",
                    "the nightly probe could not reach a declared URL",
                    "Check the endpoint and update acquisition.urls; the probe index names "
                    "the URL that failed.",
                    repo,
                )
            )
    order = {"broken": 0, "licence": 1, "endpoint": 2, "adapter": 3, "probe": 4}
    problems.sort(key=lambda problem: (order.get(problem.kind, 9), problem.source_id))
    return problems


def _needs_adapter(source: Source) -> bool:
    """True when a source declares a method that nothing in the repo can read.

    Both the index badge and the work list ask this, so the answer lives in one place. A
    ``search:`` block counts only when it declares a ``url``: a form (FreeBMD) is not
    something the generic engine can query.
    """
    return source.adapter is None and not source.search_url and source.method not in ("", "manual")


def _problem(source: Source, kind: str, summary: str, fix: str, repo: str | None) -> Problem:
    """Assemble one Problem, including the pre-filled issue link when the repo is known."""
    title = f"[source] {source.title} ({source.id}): {kind}"
    body = "\n".join(
        [
            f"**Source:** `{source.id}` (`{source.path}`)",
            f"**Provider:** {source.provider or 'unstated'}",
            f"**Finding:** {summary}",
            "",
            f"**Suggested fix:** {fix}",
        ]
    )
    url = None
    if repo:
        query = urllib.parse.urlencode({"title": title, "body": body})
        url = f"{repo.rstrip('/')}/issues/new?{query}"
    return Problem(
        source_id=source.id,
        title=source.title,
        path=source.path,
        kind=kind,
        summary=summary,
        fix=fix,
        issue_url=url,
    )


def _badge(text: str, css_class: str) -> str:
    return f'<span class="pill {css_class}">{html.escape(str(text))}</span>'


def _licence_class(licence: str) -> str:
    if licence == "open":
        return "good"
    if licence == "restricted":
        return "bad"
    return "warn"


def _state(source: Source) -> tuple[str, str]:
    """A one-word state for a source, and its badge class."""
    if source.error:
        return "broken", "bad"
    if source.licence in BLOCKING_LICENCES:
        return "licence", "warn"
    if source.adapter:
        return "adapter", "good"
    if source.search_url:
        return "search", "good"
    if _needs_adapter(source):
        return "needs-adapter", "warn"
    return "manual", "mute"


CSS = """
:root{color-scheme:dark}
*{box-sizing:border-box}
body{margin:0;background:#0b0f14;color:#dbe4ee;font:15px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}
a{color:#7cc4ff}
.wrap{max-width:980px;margin:0 auto;padding:0 14px 48px}
header{position:sticky;top:0;z-index:2;background:#0b0f14f2;backdrop-filter:blur(6px);border-bottom:1px solid #1d2733;padding:10px 14px;margin:0 -14px 16px}
h1{font-size:17px;margin:0 0 2px;font-weight:650}
h1 .id{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;color:#8fa6bd;font-weight:400;font-size:13px}
h2{font-size:13px;text-transform:uppercase;letter-spacing:.08em;color:#7d8fa3;margin:24px 0 8px;font-weight:600}
h3{font-size:15px;margin:16px 0 6px}
a.back{font-size:13px}
nav.top{display:flex;gap:14px;margin-top:8px;font-size:13px}
nav.top a{color:#9fb4c9;text-decoration:none}
nav.top a.active{color:#7cc4ff;font-weight:600}
.card{background:#111823;border:1px solid #1d2733;border-radius:12px;padding:12px 14px;margin:0 0 10px}
.pill{display:inline-block;padding:2px 9px;border-radius:999px;font-size:12px;font-weight:600;border:1px solid transparent}
.good{background:#12341f;color:#6ee7a0;border-color:#1e5c33}
.bad{background:#3a1418;color:#ff8b93;border-color:#6b2530}
.warn{background:#3a2c10;color:#f0c674;border-color:#6b5320}
.mute{background:#1a2330;color:#93a7bd;border-color:#25313f}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:8px}
.stat{background:#0e1620;border:1px solid #1d2733;border-radius:10px;padding:9px 11px}
.stat b{display:block;font-size:22px;line-height:1.15;font-variant-numeric:tabular-nums}
.stat span{font-size:11px;color:#7d8fa3;text-transform:uppercase;letter-spacing:.06em}
table{width:100%;border-collapse:collapse;font-size:13px}
td,th{padding:6px 8px 6px 0;text-align:left;vertical-align:top;border-bottom:1px solid #17212c}
th{color:#7d8fa3;font-weight:600;font-size:11px;text-transform:uppercase;letter-spacing:.06em}
tr:last-child td{border-bottom:0}
.mono{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px;color:#8fa6bd}
.note{color:#93a7bd;font-size:12.5px}
dl.kv{display:grid;grid-template-columns:170px 1fr;gap:3px 12px;margin:0;font-size:13.5px}
dl.kv dt{color:#7d8fa3}
dl.kv dd{margin:0}
form.filter{display:flex;gap:8px;margin:0 0 12px}
input[type=search],input[type=text]{background:#0e1620;border:1px solid #25313f;color:#dbe4ee;border-radius:8px;padding:7px 10px;font-size:14px;min-width:220px}
button{background:#1d4f7a;border:0;color:#eaf3ff;border-radius:8px;padding:8px 13px;font-size:13px;font-weight:600;cursor:pointer}
button.ghost{background:#1a2330;color:#9fb4c9}
pre.yaml{white-space:pre-wrap;word-break:break-word;background:#0e1620;border:1px solid #1d2733;border-radius:8px;padding:10px;font-size:12px;max-height:420px;overflow:auto}
pre.yaml code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace}
svg.map{width:100%;height:auto;background:#0e1620;border:1px solid #1d2733;border-radius:12px;display:block}
svg.map .graticule{stroke:#1d2733;stroke-width:1}
svg.map .marker{fill:#7cc4ff;fill-opacity:.75;stroke:#cfe6ff;stroke-width:.6}
svg.map text{fill:#9fb4c9;font-size:9px}
ul.plain{list-style:none;margin:0;padding:0}
ul.plain li{padding:7px 0;border-bottom:1px solid #17212c}
ul.plain li:last-child{border-bottom:0}
.problem{border-color:#2a2438;background:#14121c}
.problem .head{display:flex;gap:8px;align-items:baseline;flex-wrap:wrap}
.problem .fix{color:#c3cfdd;font-size:13px;margin:4px 0 7px}
.tag{font-size:11px;text-transform:uppercase;letter-spacing:.07em;color:#8fa6bd}
.attr{color:#7d8fa3;font-size:12px}
.filtered{color:#93a7bd;font-size:12.5px}
"""


def _page(title: str, active: str, body: str) -> str:
    """Wrap a body in the shared shell: title, sticky header and top navigation."""
    links = [
        ("/", "Sources", "sources"),
        ("/map", "Map", "map"),
        ("/problems", "Needs work", "problems"),
    ]
    nav = "".join(
        f'<a class="{"active" if key == active else ""}" href="{href}">{label}</a>'
        for href, label, key in links
    )
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta name="color-scheme" content="dark">'
        f"<title>{html.escape(title)} - Origin Tree sources</title>"
        f'<style>{CSS}</style></head><body><div class="wrap">'
        f"<header><h1>Origin Tree sources</h1>"
        f'<div class="note">{html.escape(title)}</div>'
        f'<nav class="top">{nav}</nav></header>'
        f"{body}</div></body></html>"
    )


def _summary(sources: list[Source], problems: list[Problem]) -> str:
    licences = Counter(source.licence for source in sources)
    states = Counter(_state(source)[0] for source in sources)
    cells = [
        ("sources", len(sources), "mute"),
        (
            "needs work",
            len({problem.source_id for problem in problems}),
            "bad" if problems else "good",
        ),
    ]
    for licence, count in sorted(licences.items(), key=lambda item: -item[1]):
        cells.append((licence, count, _licence_class(licence)))
    for state, count in sorted(states.items(), key=lambda item: -item[1]):
        cells.append((state, count, "mute"))
    stats = "".join(
        f'<div class="stat"><b>{value}</b><span>{_badge(label, css)}</span></div>'
        for label, value, css in cells
    )
    return f'<div class="grid">{stats}</div>'


def render_index(sources: list[Source], problems: list[Problem] | None = None, q: str = "") -> str:
    """The front page: a summary, a filter, and every source grouped by country."""
    problems = problems or []
    needle = q.strip().lower()
    if needle:
        shown = [
            source
            for source in sources
            if needle
            in " ".join(
                (source.id, source.title, source.provider, source.places, source.path)
            ).lower()
        ]
    else:
        shown = sources

    body = ["<h2>Catalog</h2>", _summary(sources, problems)]
    body.append(
        '<form class="filter" action="/" method="get">'
        f'<input type="search" name="q" value="{html.escape(q)}" '
        'placeholder="filter by title, provider, place or id">'
        "<button>Filter</button>"
        + ('<a class="attr" href="/">clear</a>' if needle else "")
        + "</form>"
    )
    if needle:
        body.append(
            f'<div class="filtered">{len(shown)} of {len(sources)} match {html.escape(q)!r}</div>'
        )

    groups: dict[str, list[Source]] = {}
    for source in shown:
        groups.setdefault(source.country or "top level", []).append(source)
    for country, group in sorted(groups.items(), key=lambda item: item[0]):
        label = COUNTRIES.get(country, (country,))[0]
        body.append(f"<h2>{html.escape(label)} ({len(group)})</h2>")
        body.append(
            "<table><tr><th>Source</th><th>Provider</th><th>State</th>"
            "<th>Licence</th><th>Method</th></tr>"
        )
        for source in sorted(group, key=lambda item: item.title.lower()):
            state, css = _state(source)
            body.append(
                f'<tr><td><a href="/source/{html.escape(source.id)}">'
                f"{html.escape(source.title)}</a>"
                f'<div class="attr mono">{html.escape(source.path)}</div></td>'
                f"<td>{html.escape(source.provider)}</td>"
                f"<td>{_badge(state, css)}</td>"
                f"<td>{_badge(source.licence, _licence_class(source.licence))}</td>"
                f'<td class="mono">{html.escape(source.method or "-")}</td></tr>'
            )
        body.append("</table>")
    return _page("Catalog", "sources", "".join(body))


def _project(lat: float, lon: float) -> tuple[float, float]:
    """Equirectangular projection onto the SVG canvas."""
    x = (lon + 180.0) / 360.0 * MAP_WIDTH
    y = (90.0 - lat) / 180.0 * MAP_HEIGHT
    return round(x, 1), round(y, 1)


def render_map(sources: list[Source]) -> str:
    """Countries and US states named by coverage, drawn on a plain equirectangular grid."""
    points, worldwide, unmapped = coverage_points(sources)
    parts = [
        f'<svg class="map" viewBox="0 0 {MAP_WIDTH} {MAP_HEIGHT}" role="img" '
        'aria-label="Countries covered by the source catalog">'
    ]
    for lon in range(-180, 181, 30):
        x, _ = _project(0.0, float(lon))
        parts.append(f'<line class="graticule" x1="{x}" y1="0" x2="{x}" y2="{MAP_HEIGHT}"/>')
    for lat in range(-60, 61, 30):
        _, y = _project(float(lat), 0.0)
        parts.append(f'<line class="graticule" x1="0" y1="{y}" x2="{MAP_WIDTH}" y2="{y}"/>')
    for point in points:
        x, y = _project(point.lat, point.lon)
        radius = min(16.0, 3.0 + point.count)
        parts.append(
            f'<circle class="marker" cx="{x}" cy="{y}" r="{radius}">'
            f"<title>{html.escape(point.label)}: {point.count}</title></circle>"
        )
        parts.append(f'<text x="{x + radius + 2}" y="{y + 3}">{html.escape(point.label)}</text>')
    parts.append("</svg>")

    body = ["<h2>Coverage map</h2>"]
    body.append(
        '<div class="note">Each marker is a country or US state named in a source\'s '
        "coverage. The marker sits at the country's centre, not at a record, and a source "
        "that says it covers the world is listed below rather than pinned to one country."
        "</div>"
    )
    body.append("".join(parts))
    body.append("<h2>Markers</h2><table><tr><th>Place</th><th>Sources</th></tr>")
    for point in points:
        body.append(f"<tr><td>{html.escape(point.label)}</td><td>{point.count}</td></tr>")
    body.append("</table>")
    if worldwide:
        body.append(f'<h2>Worldwide ({len(worldwide)})</h2><ul class="plain">')
        for source in sorted(worldwide, key=lambda item: item.title.lower()):
            body.append(
                f'<li><a href="/source/{html.escape(source.id)}">'
                f"{html.escape(source.title)}</a></li>"
            )
        body.append("</ul>")
    if unmapped:
        body.append(
            f'<h2>Not on the map ({len(unmapped)})</h2><div class="note">These sources '
            "name no country the map knows and do not claim worldwide coverage. Their own "
            'coverage words are on each page.</div><ul class="plain">'
        )
        for source in sorted(unmapped, key=lambda item: item.title.lower()):
            body.append(
                f'<li><a href="/source/{html.escape(source.id)}">'
                f"{html.escape(source.title)}</a> "
                f'<span class="attr">{html.escape(source.places)}</span></li>'
            )
        body.append("</ul>")
    return _page("Map", "map", "".join(body))


def render_problems(problems: list[Problem], repo: str | None = None) -> str:
    """The work list: one card per source, each with a button that opens an issue."""
    body = ["<h2>Needs work</h2>"]
    if not problems:
        body.append('<div class="card note">Nothing needs a person right now.</div>')
        return _page("Needs work", "problems", "".join(body))
    body.append(
        '<div class="note">A source appears here when a licence needs reading, an endpoint '
        "or adapter is missing, or the nightly probe cannot reach it. Each button opens a "
        "new issue with the detail filled in.</div>"
    )
    for problem in problems:
        button = (
            f'<a href="{html.escape(problem.issue_url)}"><button>Open issue</button></a>'
            if problem.issue_url
            else '<span class="attr">Set [project.urls] Repository to open issues</span>'
        )
        body.append(
            '<div class="card problem"><div class="head">'
            f"{_badge(problem.kind, _problem_class(problem.kind))}"
            f'<a href="/source/{html.escape(problem.source_id)}">'
            f"{html.escape(problem.title)}</a>"
            f'<span class="attr mono">{html.escape(problem.path)}</span></div>'
            f'<div class="fix">{html.escape(problem.summary)}. {html.escape(problem.fix)}</div>'
            f"{button}</div>"
        )
    return _page("Needs work", "problems", "".join(body))


def _problem_class(kind: str) -> str:
    return {"broken": "bad", "licence": "warn", "endpoint": "warn"}.get(kind, "mute")


def _schema_table(source: Source) -> str:
    """The declared table shape, rendered as a table. Empty when the manifest declares none."""
    entity = (source.raw.get("schema") or {}).get("entity")
    if not isinstance(entity, list) or not entity:
        return '<div class="note">The manifest declares no schema.entity block.</div>'
    rows = []
    for field in entity:
        if isinstance(field, dict):
            rows.append(
                f'<tr><td class="mono">{html.escape(str(field.get("name", "")))}</td>'
                f"<td>{html.escape(str(field.get('type', '')))}</td></tr>"
            )
    return "<table><tr><th>Column</th><th>Type</th></tr>" + "".join(rows) + "</table>"


def _acquisition_block(source: Source) -> str:
    """The declared URLs, or the reason there are none. One place builds the links."""
    if source.error:
        return f'<div class="note">{html.escape(source.error)}</div>'
    if not source.urls:
        return '<div class="note">No acquisition URL is declared.</div>'
    items = "".join(
        f"<li>{_badge(entry['type'], 'mute')} "
        f'<a class="mono" href="{html.escape(entry["url"])}">{html.escape(entry["url"])}</a>'
        "</li>"
        for entry in source.urls
    )
    return f'<ul class="plain">{items}</ul>'


def _preview_section(source: Source) -> str:
    """A live sample form for sources the generic engine can query, or an explanation."""
    if not source.has_search:
        return (
            '<div class="note">This source has no search block, so the generic engine '
            "cannot sample it. Its adapter, when one exists, knows how to read it.</div>"
        )
    if not source.search_url:
        return (
            '<div class="note">This source is read through a form, not a URL, so there is '
            "nothing generic to sample.</div>"
        )
    return (
        '<form class="filter" action="/source/'
        f'{html.escape(source.id)}/preview" method="get">'
        '<input type="text" name="q" placeholder="a name to look up in this source">'
        "<button>Fetch sample</button></form>"
        '<div class="note">The sample asks the source\'s own endpoint with the query and '
        "shows the first few records. It writes nothing and can be slow or unavailable.</div>"
    )


def render_source(source: Source, probe: dict[str, dict] | None = None) -> str:
    """Everything one manifest says, in one page, with a live sample when possible."""
    state, css = _state(source)
    probe_entry = (probe or {}).get(source.id) or {}
    body = [
        '<div class="note"><a class="back" href="/">&larr; All sources</a></div>',
        f'<h1>{html.escape(source.title)} <span class="id">{html.escape(source.id)}</span></h1>',
        "<div>"
        f"{_badge(state, css)} "
        f"{_badge(source.licence, _licence_class(source.licence))} "
        f"{_badge(source.method or 'method unstated', 'mute')} "
        f'<span class="attr mono">{html.escape(source.path)}</span></div>',
        '<h2>What it offers</h2><div class="card"><dl class="kv">'
        f"<dt>Provider</dt><dd>{html.escape(source.provider or 'unstated')}</dd>"
        f"<dt>Coverage</dt><dd>{html.escape(source.places or 'unstated')}</dd>"
        f"<dt>Dates</dt><dd>{html.escape(source.dates or 'unstated')}</dd>"
        f"<dt>Entities</dt><dd>{html.escape(', '.join(source.entities) or 'unstated')}</dd>"
        f"<dt>Adapter</dt><dd>{html.escape(source.adapter or 'none')}</dd>"
        f"<dt>Probe</dt><dd>{html.escape(str(probe_entry.get('freshness') or 'not probed'))}</dd>"
        "</dl></div>",
        '<h2>Acquisition</h2><div class="card">',
        _acquisition_block(source),
        "</div>",
        '<h2>Declared table</h2><div class="card">',
        _schema_table(source),
        "</div>",
        '<h2>Live preview</h2><div class="card">',
        _preview_section(source),
        "</div>",
    ]
    licence = source.raw.get("licence") or {}
    if source.licence_note:
        body.append('<h2>Licence</h2><div class="card">')
        body.append(
            f"<div>{_badge(source.licence, _licence_class(source.licence))}</div>"
            f'<p class="note">{html.escape(source.licence_note)}</p>'
        )
        if licence.get("url"):
            body.append(
                f'<a class="mono" href="{html.escape(str(licence["url"]))}">'
                f"{html.escape(str(licence['url']))}</a>"
            )
        body.append("</div>")
    joins = source.raw.get("joins")
    if joins:
        body.append('<h2>How it joins</h2><div class="card">')
        if isinstance(joins, list):
            for join in joins:
                if isinstance(join, dict):
                    body.append(
                        f"<div>{_badge(str(join.get('target', '')), 'mute')} "
                        f"{html.escape(str(join.get('via', '')))}</div>"
                    )
        body.append("</div>")
    body.append(
        '<h2>The manifest</h2><div class="card">'
        '<details><summary class="attr">Show the full manifest</summary>'
        f'<pre class="yaml"><code>{html.escape(source.text)}</code></pre></details></div>'
    )
    return _page(source.title, "sources", "".join(body))


def render_preview(source: Source, query: str, fetch=None) -> tuple[int, str, str]:
    """The preview page: the fetched rows, or the reason the fetch could not happen."""
    header = (
        f'<div class="note"><a class="back" href="/source/{html.escape(source.id)}">'
        f"&larr; {html.escape(source.title)}</a></div>"
        f'<h1>Live preview <span class="id">{html.escape(source.id)}</span></h1>'
    )
    if not query.strip():
        return (
            200,
            "text/html; charset=utf-8",
            _page(
                "Live preview",
                "sources",
                header
                + '<div class="card note">Enter a name to look up; nothing was fetched.</div>',
            ),
        )
    try:
        from . import search

        result = search.preview_records(source.raw, query, fetch=fetch)
    except Exception as exc:
        return (
            200,
            "text/html; charset=utf-8",
            _page(
                "Live preview",
                "sources",
                header
                + '<div class="card">'
                + _badge("could not fetch", "bad")
                + f'<p class="note">{html.escape(str(exc))}</p></div>',
            ),
        )

    rows = result.get("rows") or []
    body = [header]
    total = result.get("total")
    body.append(
        '<div class="card note">'
        f"Query {html.escape(str(result.get('query', '')))!r}."
        + (f" The source reports {html.escape(str(total))} matches." if total else "")
        + f" Showing {len(rows)}.</div>"
    )
    if not rows:
        body.append('<div class="card note">No records came back for that query.</div>')
    else:
        body.append("<table><tr><th>Title</th><th>Date</th><th>Record</th></tr>")
        for row in rows:
            title = html.escape(str(row.get("title") or row.get("record_key") or ""))
            url = str(row.get("record_url") or "")
            # The record URL comes from the source's own response, so only an http(s) one
            # becomes a link; anything else is shown as the text it is.
            if urllib.parse.urlsplit(url).scheme in ("http", "https"):
                title = f'<a href="{html.escape(url)}">{title}</a>'
            body.append(
                f"<tr><td>{title}</td>"
                f'<td class="mono">{html.escape(str(row.get("record_date") or ""))}</td>'
                f'<td class="mono">{html.escape(str(row.get("record_key") or ""))}</td></tr>'
            )
        body.append("</table>")
    return 200, "text/html; charset=utf-8", _page("Live preview", "sources", "".join(body))


def _find(catalog: list[Source], source_id: str) -> Source | None:
    for source in catalog:
        if source.id == source_id:
            return source
    return None


def route(
    path: str,
    query: dict[str, list[str]],
    catalog: list[Source],
    *,
    problems: list[Problem] | None = None,
    probe: dict[str, dict] | None = None,
    repo: str | None = None,
    fetch=None,
) -> tuple[int, str, str]:
    """Map a request to (status, content type, body). Separated from the socket so tests
    can exercise every page without binding a port."""
    problems = problems if problems is not None else attention(catalog, probe, repo)
    parts = [part for part in path.split("/") if part]
    if not parts:
        q = (query.get("q") or [""])[0]
        return 200, "text/html; charset=utf-8", render_index(catalog, problems, q)
    if parts == ["map"]:
        return 200, "text/html; charset=utf-8", render_map(catalog)
    if parts == ["problems"]:
        return 200, "text/html; charset=utf-8", render_problems(problems, repo)
    if parts[0] == "source" and len(parts) >= 2:
        source = _find(catalog, parts[1])
        if source is None:
            return (
                404,
                "text/html; charset=utf-8",
                _page("Not found", "sources", '<div class="card">No such source.</div>'),
            )
        if len(parts) == 3 and parts[2] == "preview":
            q = (query.get("q") or [""])[0]
            return render_preview(source, q, fetch=fetch)
        if len(parts) == 2:
            return 200, "text/html; charset=utf-8", render_source(source, probe)
    return (
        404,
        "text/html; charset=utf-8",
        _page("Not found", "sources", '<div class="card">No such page.</div>'),
    )


class _Handler(BaseHTTPRequestHandler):
    """Serve the four routes. Catalog-level state is attached to the class by ``serve``."""

    server_version = "origin-tree-browse/1.0"
    catalog: ClassVar[list[Source]] = []
    problems: ClassVar[list[Problem]] = []
    probe: ClassVar[dict[str, dict]] = {}
    repo: ClassVar[str | None] = None
    fetch: ClassVar = None

    def do_GET(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        query = urllib.parse.parse_qs(parsed.query)
        status, content_type, body = route(
            parsed.path,
            query,
            self.catalog,
            problems=self.problems,
            probe=self.probe,
            repo=self.repo,
            fetch=self.fetch,
        )
        payload = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)


def serve(
    sources_root: Path | str = "sources",
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    project_root: Path | str | None = None,
    probe_index: Path | str | None = Path("catalog/index.json"),
    announce=None,
    fetch=None,
) -> int:
    """Serve the browser until interrupted. Returns 0 on a clean stop.

    The catalog is read once at startup. ``announce`` is an optional callable for the
    caller to report the bound address and the stop; nothing here writes to stdout.
    """
    catalog = load_sources(sources_root)
    probe = load_probe_index(probe_index)
    repo = repo_url(project_root) if project_root is not None else repo_url()
    problems = attention(catalog, probe, repo)

    handler = type(
        "BoundHandler",
        (_Handler,),
        {
            "catalog": catalog,
            "problems": problems,
            "probe": probe,
            "repo": repo,
            "fetch": fetch,
        },
    )
    server = ThreadingHTTPServer((host, port), handler)
    if announce:
        bound_host, bound_port = server.server_address[:2]
        address = f"http://{bound_host}:{bound_port}/"  # ENDPOINT_EXEMPT: the bound address, not a source endpoint
        announce(f"serving {len(catalog)} source(s) on {address}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        if announce:
            announce("stopped")
    finally:
        server.server_close()
    return 0
