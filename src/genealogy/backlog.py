"""Rank the catalog for adapter work: what has no adapter and no ``search:`` block.

The catalog's job is to describe where records live; an adapter's job is to read them.
Nothing in the repo compared the two, so the gap stayed invisible - most manifests are
served by neither a purpose-built adapter nor the generic search engine, and no command
said which ones.

This module produces that list as **facts plus a declared order**, and stops there. It
measures only what the repo already knows:

* Coverage. A purpose-built adapter names its manifest path in its own module, and a
  manifest with a ``search:`` block is served by the generic engine. Both are excluded
  from the backlog, and the counts are reported so an excluded manifest is never quietly
  missing.
* Whether the endpoint answers a bare request keyless. That comes from the probe index the
  nightly run already writes, not from a new network call, so this command is offline and
  costs nothing per run. A manifest that declares no URL is reported as *nothing to check*
  rather than as dead, and a URL the probe could not test bare (a `query_endpoint` that
  answered 400) as *not bare-checkable* rather than as dead - the same distinctions the
  probe itself draws.
* The licence the manifest declares, and the ``auth`` it declares.
* The manifest's own ``size_estimate``, ``refresh`` and ``coverage`` strings, carried
  through verbatim as claims. They are prose written by whoever catalogued the source, not
  measurements, and this module does not turn them into a score.

**The order is a judgement, not a measurement, and it is Josh's.** ``TIERS`` is
categorical on purpose - no weights, no thresholds, no invented numbers - so the only
thing to review is the ordering rule. Editing that tuple is how the order changes.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

#: Manifest path mentioned by an adapter module, e.g. ``sources/wikidata.yaml`` in a
#: docstring or a ``Path(...)`` default. Adapters name their manifest rather than loading
#: one by convention, which is what makes coverage derivable instead of guesswork.
_MANIFEST_REFERENCE = re.compile(r"sources/[\w./-]+\.yaml")

#: Ordered best-to-worst. Each entry is (tier, what it means). No numbers: a tier is a
#: category, so there is nothing here to tune and nothing invented.
TIERS: tuple[tuple[str, str], ...] = (
    (
        "answers-keyless-open",
        "the declared URL answers, the manifest declares no auth, licence open",
    ),
    (
        "answers-keyless-needs-check",
        "the declared URL answers keyless; the licence needs a human read",
    ),
    (
        "reachable-gated",
        "reachable, but the endpoint or the manifest wants a key, a login or a browser",
    ),
    ("blocked-licence", "licence declares restricted: catalogued to record why it cannot ship"),
    ("blocked-endpoint", "no URL declared, or the declared URL does not answer"),
)


@dataclass(frozen=True)
class Candidate:
    """One manifest that lacks both a purpose-built adapter and a search block."""

    source_id: str
    manifest: str
    where: str
    method: str
    licence: str
    auth: str
    probe: str
    tier: str
    tier_reason: str
    size_estimate: str
    refresh: str
    url_types: str


def _split_manifest_path(path: Path, manifests_root: Path) -> str:
    """Describe a manifest's position under the manifests root: 'us/land', or '' at top level."""
    parts = path.parent.relative_to(manifests_root).parts
    return "/".join(parts)


def adapter_coverage(manifests_root: Path, src_root: Path) -> dict[str, str]:
    """Map resolved manifest path to the adapter module that names it.

    Derived by scanning the modules for manifest paths rather than from a registry: a
    registry would be a second place to forget, and the quality gate already requires every
    path a module names to exist. Paths are resolved against the repo root, inferred from
    the module's own location, so a relative ``--root`` cannot silently match nothing.

    ``cli.py`` is the one module that is not an adapter: it carries manifest paths as
    argparse defaults so a subcommand knows what to load. It mentions those paths without
    ingesting them, and because it sorts last it would overwrite the real adapter's claim -
    crediting the CLI for coverage a module does own. So an adapter's claim wins over the
    CLI's. The CLI is still credited when nothing else names the path: that case means no
    adapter follows the naming convention, and dropping the manifest from coverage would
    change the count rather than correct its attribution.
    """
    repo_root = src_root.resolve().parent.parent
    manifests_root = manifests_root.resolve()

    def mentions(module: Path) -> set[str]:
        text = module.read_text(encoding="utf-8")
        found: set[str] = set()
        for reference in _MANIFEST_REFERENCE.findall(text):
            candidate = (repo_root / reference).resolve()
            if candidate.exists() and manifests_root in candidate.parents:
                found.add(str(candidate))
        return found

    modules = sorted(src_root.glob("*.py"))
    # Adapters first, so a real adapter's claim can never be overwritten by the CLI's.
    coverage: dict[str, str] = {
        key: module.stem for module in modules if module.stem != "cli" for key in mentions(module)
    }
    # The CLI fills the gaps only: dropping its unique mentions would change counts, and
    # the defect being fixed is misattribution, not coverage.
    cli_module = src_root / "cli.py"
    if cli_module.exists():
        coverage |= dict.fromkeys(mentions(cli_module) - coverage.keys(), "cli")
    return coverage


def _generic_search_coverage(manifest: dict) -> bool:
    return bool(manifest.get("search"))


def load_probe_index(path: Path | str | None) -> dict[str, dict]:
    """Read the nightly probe's index as {source id: entry}. Absent or unreadable means {}."""
    if path is None:
        return {}
    index_path = Path(path)
    if not index_path.exists():
        return {}
    try:
        data = json.loads(index_path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return {}
    entries = data.get("entries") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        return {}
    return {str(entry.get("id")): entry for entry in entries if isinstance(entry, dict)}


def _probe_verdict(entry: dict | None) -> tuple[str, bool, bool]:
    """Summarise a probe entry as (text, answers, gated).

    ``answers`` is true only for a URL the probe itself called reachable. A 4xx that means
    "key or login required" counts as reachable but gated, mirroring ``probe._classify``,
    so a gated source is never described here as dead.
    """
    if entry is None:
        return "not probed yet", False, False
    urls = [url for url in (entry.get("urls") or []) if isinstance(url, dict)]
    if not urls:
        return "nothing to check (no URL declared)", False, False
    statuses = {str(url.get("status")) for url in urls}
    codes = [url.get("http_status") for url in urls]
    if statuses == {"unknown"}:
        return "nothing to check (no URL declared)", False, False
    # The probe keeps a gated URL's status at "ok" and says access-controlled in `error`,
    # so the gate has to be read from the error text or the code, not from the status.
    gated = any(
        "access-controlled" in str(url.get("error") or "").lower()
        or url.get("http_status") in (401, 403, 429)
        for url in urls
    )
    answers = bool(statuses & {"ok", "gated"})
    if not answers:
        # A failed URL outranks an unchecked one: a source with one dead endpoint
        # and one untestable endpoint is dead, not untestable. The probe's source-level
        # freshness already draws this line (any failure demotes to `failed`), and the
        # backlog must agree or it reports a failed source as merely untestable.
        if "failed" in statuses:
            return "does not answer", False, False
        # `unchecked` is the probe saying it could not test this URL at all - a 400
        # from an endpoint the manifest itself types `query_endpoint`, which answers
        # only to a query the probe does not send. That is not the same claim as
        # "does not answer", and describing it that way would report a working
        # source as dead.
        if "unchecked" in statuses:
            return "not bare-checkable (HTTP 400 to a bare request)", False, False
        return "does not answer", False, False
    codes_text = ", ".join(str(code) for code in codes if code) or "no status"
    if gated:
        return f"reachable but gated (HTTP {codes_text})", True, True
    return f"answers (HTTP {codes_text})", True, False


def _declared_url_types(manifest: dict) -> str:
    """The URL kinds a manifest declares, e.g. ``api+landing_page``. Empty when it declares none.

    Read from the manifest rather than the probe index so the row still describes the source
    when the probe has not run. The tier says whether the URL answered; this says what answered,
    and those are different facts: a landing page that answers is a page, not an endpoint.
    """
    entries = (manifest.get("acquisition") or {}).get("urls") or []
    kinds: list[str] = []
    for entry in entries:
        kind = entry.get("type") if isinstance(entry, dict) else None
        if isinstance(kind, str) and kind not in kinds:
            kinds.append(kind)
    return "+".join(kinds)


def _tier_for(licence: str, auth: str, answers: bool, gated: bool) -> tuple[str, str]:
    """Pick a tier and say why, in the manifest's own terms."""
    descriptions = dict(TIERS)
    if licence == "restricted":
        return "blocked-licence", descriptions["blocked-licence"]
    if not answers:
        return "blocked-endpoint", descriptions["blocked-endpoint"]
    keyless = auth in ("none", "")
    if not keyless or gated:
        return "reachable-gated", descriptions["reachable-gated"]
    if licence == "open":
        return "answers-keyless-open", descriptions["answers-keyless-open"]
    return "answers-keyless-needs-check", descriptions["answers-keyless-needs-check"]


def build(
    manifests_root: Path,
    src_root: Path,
    probe_index: Path | None = None,
    method: str | None = None,
) -> tuple[list[Candidate], dict[str, int]]:
    """Return (candidates in tier order, counts of what was excluded and why).

    Ordering inside a tier is by source id, so two runs over the same inputs produce the
    same list and a diff between weekly runs shows only real changes.
    """
    import yaml

    manifests_root = manifests_root.resolve()
    coverage = adapter_coverage(manifests_root, src_root)
    probe = load_probe_index(probe_index)
    counts = {
        "adapter": 0,
        "generic_search": 0,
        "total": 0,
    }
    candidates: list[Candidate] = []
    for path in sorted(manifests_root.rglob("*.yaml")):
        counts["total"] += 1
        module = coverage.get(str(path.resolve()))
        if module:
            counts["adapter"] += 1
            continue
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            continue
        if _generic_search_coverage(data):
            counts["generic_search"] += 1
            continue
        licence = str((data.get("licence") or {}).get("status") or "")
        auth = str((data.get("acquisition") or {}).get("auth") or "")
        declared = str((data.get("acquisition") or {}).get("method") or "unstated")
        if method and declared != method:
            continue
        verdict, answers, gated = _probe_verdict(probe.get(str(data.get("id"))))
        tier, reason = _tier_for(licence, auth, answers, gated)
        candidates.append(
            Candidate(
                source_id=str(data.get("id")),
                manifest=str(path.relative_to(manifests_root.parent)),
                where=_split_manifest_path(path, manifests_root) or "top level",
                method=str((data.get("acquisition") or {}).get("method") or "unstated"),
                licence=licence or "unstated",
                auth=auth or "unstated",
                probe=verdict,
                tier=tier,
                tier_reason=reason,
                size_estimate=str((data.get("acquisition") or {}).get("size_estimate") or ""),
                refresh=str((data.get("acquisition") or {}).get("refresh") or ""),
                url_types=_declared_url_types(data),
            )
        )
    order = {name: position for position, (name, _) in enumerate(TIERS)}
    candidates.sort(key=lambda row: (order.get(row.tier, len(TIERS)), row.source_id))
    counts["backlog"] = len(candidates)
    return candidates, counts


def render(rows: list[Candidate], counts: dict[str, int], limit: int | None = None) -> str:
    """Render the ranked list as text. The caller decides whether to print it."""
    lines: list[str] = []
    shown = rows if limit is None else rows[:limit]
    current = None
    for row in shown:
        if row.tier != current:
            current = row.tier
            lines.append("")
            lines.append(f"{row.tier} - {row.tier_reason}")
        lines.append(f"  {row.source_id}")
        lines.append(f"    {row.manifest}  [{row.where}]")
        lines.append(
            f"    declared={row.method}  urls={row.url_types or 'none'}  "
            f"licence={row.licence}  auth={row.auth}  probe={row.probe}"
        )
        if row.size_estimate:
            lines.append(f"    size (manifest's own claim): {row.size_estimate}")
        if row.refresh:
            lines.append(f"    refresh (manifest's own claim): {row.refresh}")
    hidden = len(rows) - len(shown)
    lines.append("")
    lines.append(
        f"{counts['total']} manifest(s): {counts['adapter']} served by a named adapter, "
        f"{counts['generic_search']} by the generic search engine, "
        f"{counts['backlog']} with neither"
    )
    if hidden > 0:
        lines.append(f"{hidden} backlog entr(ies) not shown (--limit)")
    lines.append("")
    lines.append(
        "What this does not tell you: the probe fetches whatever URL the manifest declares and "
        "the urls column says what kind each one is. A row whose only URL is a landing_page "
        "answered as a page - its 200 is evidence the page exists, not that a machine-readable "
        "endpoint does. A 200 is also not evidence of records: NARA's catalog serves an HTML app "
        "shell when unauthenticated. The ranking narrows the field; it does not scope the task."
    )
    return "\n".join(lines).strip()
