"""Identity resolution: external identifiers, and the candidates they imply.

The architecture page is blunt about the two rules this module implements: a
vendor id is never the primary key, and a join is a *declared, scored, reviewable
recipe* rather than an implicit SQL join. So resolution here produces
**candidates**, never merges. A candidate becomes a real equivalence only when a
person accepts it, and that acceptance writes a ``person_link`` row.

v0 is the deterministic half, deliberately:

* Attach an external identifier to a local person (``wikidata``, ``familysearch``,
  ``loc``, ``viaf``). The local ``person_id`` stays the key; the vendor id is a
  fact about the person, not a name for them.
* Two people carrying the same identifier value under the same scheme are the
  same individual, at score 1.0, with the identifier itself as the evidence.

The scored half - fuzzy names, tolerant dates, nearby places - needs thresholds,
and thresholds are a product decision rather than a default. Nothing here invents
one. The recipe declares which schemes are safe to match on, because a GEDCOM
xref is scoped to its own file: two sources both containing ``@I1@`` are not the
same person, and matching on that scheme would merge strangers.

Every candidate carries ``evidence``, and the schema makes it non-nullable: a
proposal that cannot say why it exists is not allowed to be stored.
"""

from __future__ import annotations

import itertools
import math
import re
from datetime import UTC, datetime
from difflib import SequenceMatcher
from pathlib import Path

import duckdb
import yaml

from .ingest import _hash
from .links import add_link

DECISIONS = ("pending", "accepted", "rejected")


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def load_recipe(path: str | Path) -> dict:
    """Read a join recipe. Raises if it is not a mapping or declares no strategy."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} is not a join recipe (expected a mapping)")
    if not data.get("strategy"):
        raise ValueError(f"{path} declares no strategy")
    return data


def add_identifier(
    conn: duckdb.DuckDBPyConnection,
    person_id: str,
    scheme: str,
    value: str,
    source_id: str,
) -> None:
    """Attach an external identifier to a person. Idempotent on (person, scheme, value, source).

    The table's primary key includes ``source_id``, so two sources attesting the same
    identifier are two rows, not a conflict. Checking three columns here would drop the
    second attestation and lose the record of who else said it (decision 27, 2026-11-01).
    """
    exists = conn.execute("SELECT 1 FROM person WHERE person_id = ?", [person_id]).fetchone()
    if exists is None:
        raise ValueError(f"no person with id {person_id}")
    already = conn.execute(
        "SELECT 1 FROM person_identifier "
        "WHERE person_id = ? AND scheme = ? AND value = ? AND source_id = ?",
        [person_id, scheme, value, source_id],
    ).fetchone()
    if already is not None:
        return
    conn.execute(
        'INSERT INTO "person_identifier" (person_id, scheme, value, source_id, created_at) '
        "VALUES (?, ?, ?, ?, ?)",
        [person_id, scheme, value, source_id, _now()],
    )


def identifiers_for(conn: duckdb.DuckDBPyConnection, person_id: str) -> list[tuple[str, str, str]]:
    """Every external identifier on a person, as ``(scheme, value, source_id)``."""
    return conn.execute(
        "SELECT scheme, value, source_id FROM person_identifier "
        "WHERE person_id = ? ORDER BY scheme, value",
        [person_id],
    ).fetchall()


def _already_linked(conn: duckdb.DuckDBPyConnection, left: str, right: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM person_link WHERE person_a_id = ? AND person_b_id = ?",
            [left, right],
        ).fetchone()
        is not None
    )


def _pair_already_proposed(conn: duckdb.DuckDBPyConnection, left: str, right: str) -> bool:
    """True when this pair already carries a candidate, whatever recipe proposed it.

    Stricter than the candidate id in two ways: the id includes the recipe, so without
    this a second recipe would queue the same pair again; and it ignores the decision,
    so a rejected pair cannot come back through a different recipe. Mirrors
    ``places._pair_already_proposed`` so the two paths behave the same way.
    """
    row = conn.execute(
        "SELECT 1 FROM match_candidate WHERE (left_person_id = ? AND right_person_id = ?) "
        "OR (left_person_id = ? AND right_person_id = ?) LIMIT 1",
        [left, right, right, left],
    ).fetchone()
    return row is not None


def resolve(conn: duckdb.DuckDBPyConnection, recipe_path: str | Path) -> list[dict]:
    """Run a recipe and store any new candidates. Returns only what was newly proposed.

    Re-running is safe and, more importantly, honest: a pair that is already
    linked or already has a candidate -- accepted or rejected -- is left alone, so a
    rejection is never silently re-proposed on the next run.

    Dispatches on ``strategy``. v0 ships two: ``exact_identifier`` (shared vendor
    id, score 1.0) and ``scored`` (fuzzy names, tolerant dates, nearby places).
    """
    recipe = load_recipe(recipe_path)
    recipe_id = recipe.get("id", Path(recipe_path).stem)
    strategy = recipe["strategy"]
    if strategy == "exact_identifier":
        return _resolve_exact(conn, recipe, recipe_id)
    if strategy == "scored":
        return _resolve_scored(conn, recipe, recipe_id)
    raise ValueError(f"unsupported strategy {strategy!r}")


def _resolve_exact(conn: duckdb.DuckDBPyConnection, recipe: dict, recipe_id: str) -> list[dict]:
    """Deterministic path: shared vendor id under a declared scheme."""

    score = float(recipe.get("score", 1.0))
    proposed: list[dict] = []

    for scheme in recipe.get("schemes", []):
        rows = conn.execute(
            "SELECT value, person_id FROM person_identifier WHERE scheme = ? ORDER BY value, person_id",
            [scheme],
        ).fetchall()
        for value, group in itertools.groupby(rows, key=lambda r: r[0]):
            people = sorted({person_id for _value, person_id in group})
            for left, right in itertools.combinations(people, 2):
                if _already_linked(conn, left, right):
                    continue
                if _pair_already_proposed(conn, left, right):
                    continue
                candidate_id = _hash("candidate", left, right, recipe_id)
                evidence = f"both carry {scheme} {value}"
                conn.execute(
                    'INSERT INTO "match_candidate" (candidate_id, left_person_id, right_person_id, '
                    "score, method, evidence, recipe_id, decision, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        candidate_id,
                        left,
                        right,
                        score,
                        recipe["strategy"],
                        evidence,
                        recipe_id,
                        "pending",
                        _now(),
                    ],
                )
                proposed.append(
                    {
                        "candidate_id": candidate_id,
                        "left_person_id": left,
                        "right_person_id": right,
                        "score": score,
                        "evidence": evidence,
                        "recipe_id": recipe_id,
                    }
                )
    return proposed


#: Default weights when the recipe does not declare its own. name dominates
#: because it is almost always present; date absorbs GEDCOM fuzz; place is the
#: weakest because coordinates are often missing.
_DEFAULT_WEIGHTS = {"name": 0.5, "date": 0.3, "place": 0.2}
_DEFAULT_THRESHOLDS = {
    "name_similarity": 0.85,
    "birth_date_years": 2,
    "birth_place_km": 25.0,
}
_DEFAULT_EMIT = 0.7
_EARTH_RADIUS_KM = 6371.0
_YEAR_RE = re.compile(r"\b(\d{4})\b")


def _normalize_name(name: str | None) -> str:
    """Lowercase, strip punctuation, collapse whitespace. Empty string for None."""
    if not name:
        return ""
    text = name.lower()
    text = re.sub(r"[^\w\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _name_similarity(a: str | None, b: str | None) -> float | None:
    """SequenceMatcher ratio on normalised names. None when either side is empty."""
    na, nb = _normalize_name(a), _normalize_name(b)
    if not na or not nb:
        return None
    return SequenceMatcher(None, na, nb).ratio()


def _extract_year(date_text: str | None) -> int | None:
    """First 4-digit year in the text. GEDCOM dates are free-form; this is enough for v0."""
    if not date_text:
        return None
    match = _YEAR_RE.search(date_text)
    return int(match.group(1)) if match else None


def _year_gap(a: str | None, b: str | None) -> int | None:
    ya, yb = _extract_year(a), _extract_year(b)
    if ya is None or yb is None:
        return None
    return abs(ya - yb)


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance. Inputs in decimal degrees."""
    rlat1, rlon1, rlat2, rlon2 = (
        math.radians(lat1),
        math.radians(lon1),
        math.radians(lat2),
        math.radians(lon2),
    )
    dlat = rlat2 - rlat1
    dlon = rlon2 - rlon1
    a = math.sin(dlat / 2) ** 2 + math.cos(rlat1) * math.cos(rlat2) * math.sin(dlon / 2) ** 2
    return 2 * _EARTH_RADIUS_KM * math.asin(math.sqrt(a))


def _birth_place_coords(
    conn: duckdb.DuckDBPyConnection, person_id: str
) -> tuple[float, float] | None:
    """Birth place lat/long for a person, or None if missing or uncoordinated.

    Joins person -> event (Birth) -> place. Returns None when the person has no
    birth event, no place, or the place has no coordinates.
    """
    row = conn.execute(
        "SELECT p.latitude, p.longitude FROM event e "
        "JOIN participation pt ON pt.event_id = e.event_id "
        "LEFT JOIN place p ON p.place_id = e.place_id "
        "WHERE pt.person_id = ? AND e.type = 'Birth' "
        "ORDER BY e.event_id LIMIT 1",
        [person_id],
    ).fetchone()
    if row is None or row[0] is None or row[1] is None:
        return None
    return float(row[0]), float(row[1])


def _place_distance_km(conn: duckdb.DuckDBPyConnection, left: str, right: str) -> float | None:
    """Haversine distance between birth places, or None when either lacks coords."""
    a = _birth_place_coords(conn, left)
    b = _birth_place_coords(conn, right)
    if a is None or b is None:
        return None
    return _haversine_km(a[0], a[1], b[0], b[1])


def _score_pair(
    conn: duckdb.DuckDBPyConnection,
    left: dict,
    right: dict,
    weights: dict[str, float],
    thresholds: dict[str, float],
) -> tuple[float, list[str], list[str]] | None:
    """Score one pair. Returns (score, matched_signals, failed_signals) or None.

    None means the pair has no usable signal at all, or a present signal failed
    its gate. The caller decides whether to emit based on the combined score.
    """
    name_sim = _name_similarity(left["canonical_name"], right["canonical_name"])
    date_gap = _year_gap(left.get("birth_date"), right.get("birth_date"))
    place_km = _place_distance_km(conn, left["person_id"], right["person_id"])

    available: dict[str, tuple[float, float, bool]] = {}
    matched: list[str] = []
    failed: list[str] = []
    missing: list[str] = []

    if name_sim is not None:
        gate = name_sim >= thresholds["name_similarity"]
        available["name"] = (weights["name"], name_sim, gate)
        (matched if gate else failed).append(f"name_sim={name_sim:.3f}")
    else:
        missing.append("name")

    if date_gap is not None:
        gate = date_gap <= thresholds["birth_date_years"]
        available["date"] = (weights["date"], float(date_gap), gate)
        (matched if gate else failed).append(f"date_gap={date_gap}y")
    else:
        missing.append("date")

    if place_km is not None:
        gate = place_km <= thresholds["birth_place_km"]
        available["place"] = (weights["place"], place_km, gate)
        (matched if gate else failed).append(f"place_km={place_km:.1f}")
    else:
        missing.append("place")

    if not available:
        return None
    if failed:
        return None

    total_weight = sum(w for w, _, _ in available.values())
    weighted_sum = sum(
        w * _signal_score(key, val, thresholds) for key, (w, val, _) in available.items()
    )
    combined = weighted_sum / total_weight
    return combined, matched, missing


def _signal_score(key: str, value: float, thresholds: dict[str, float]) -> float:
    """Map a raw signal value onto [0, 1] for the weighted average.

    Name similarity is already in [0, 1]. Date and place map linearly from 1.0 at
    a perfect match down to 0.0 at the gate boundary, so a pair that only just
    clears a gate contributes nothing to the weighted sum. The emit threshold is
    therefore the binding constraint for near-boundary pairs, not the gates: the
    gates decide which signals count, the emit threshold decides whether the
    combination is worth proposing. That is deliberate, and it makes this
    strategy precision-first - it proposes near-identical records and leaves the
    looser matches unproposed rather than filling the review queue with them.
    Weights and the emit threshold are the author's defaults, not the owner's
    thresholds; they are the first thing to tune against real candidates.
    """
    if key == "name":
        return value
    if key == "date":
        max_years = thresholds["birth_date_years"]
        return max(0.0, 1.0 - value / max_years) if max_years else 1.0
    if key == "place":
        max_km = thresholds["birth_place_km"]
        return max(0.0, 1.0 - value / max_km) if max_km else 1.0
    return 0.0


def _resolve_scored(conn: duckdb.DuckDBPyConnection, recipe: dict, recipe_id: str) -> list[dict]:
    """Fuzzy matching on names, dates, and places. Every pair is scored."""
    thresholds = {**_DEFAULT_THRESHOLDS, **recipe.get("thresholds", {})}
    weights = {**_DEFAULT_WEIGHTS, **recipe.get("weights", {})}
    emit_threshold = float(recipe.get("emit_threshold", _DEFAULT_EMIT))
    method = recipe["strategy"]

    people = conn.execute(
        "SELECT person_id, canonical_name, birth_date FROM person ORDER BY person_id"
    ).fetchall()
    rows = [
        {"person_id": pid, "canonical_name": name, "birth_date": bdate}
        for pid, name, bdate in people
    ]

    proposed: list[dict] = []
    for left, right in itertools.combinations(rows, 2):
        a, b = sorted([left, right], key=lambda r: r["person_id"])
        if _already_linked(conn, a["person_id"], b["person_id"]):
            continue
        if _pair_already_proposed(conn, a["person_id"], b["person_id"]):
            continue
        candidate_id = _hash("candidate", a["person_id"], b["person_id"], recipe_id)
        result = _score_pair(conn, a, b, weights, thresholds)
        if result is None:
            continue
        combined, matched, missing = result
        if combined < emit_threshold:
            continue
        evidence_parts = ["scored match: " + ", ".join(matched)]
        if missing:
            evidence_parts.append("skipped signals: " + ", ".join(missing))
        evidence = "; ".join(evidence_parts)
        conn.execute(
            'INSERT INTO "match_candidate" (candidate_id, left_person_id, right_person_id, '
            "score, method, evidence, recipe_id, decision, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                candidate_id,
                a["person_id"],
                b["person_id"],
                round(combined, 6),
                method,
                evidence,
                recipe_id,
                "pending",
                _now(),
            ],
        )
        proposed.append(
            {
                "candidate_id": candidate_id,
                "left_person_id": a["person_id"],
                "right_person_id": b["person_id"],
                "score": round(combined, 6),
                "evidence": evidence,
                "recipe_id": recipe_id,
            }
        )
    return proposed


def list_candidates(
    conn: duckdb.DuckDBPyConnection, decision: str | None = "pending"
) -> list[tuple]:
    """Candidates, newest recipe run last. ``decision=None`` returns every proposal."""
    sql = (
        "SELECT c.candidate_id, c.left_person_id, lp.canonical_name, c.right_person_id, "
        "rp.canonical_name, c.score, c.method, c.evidence, c.decision "
        "FROM match_candidate c "
        "LEFT JOIN person lp ON lp.person_id = c.left_person_id "
        "LEFT JOIN person rp ON rp.person_id = c.right_person_id "
    )
    params: list = []
    if decision is not None:
        sql += "WHERE c.decision = ? "
        params.append(decision)
    sql += "ORDER BY c.score DESC, c.created_at, c.candidate_id"
    return conn.execute(sql, params).fetchall()


def decide(
    conn: duckdb.DuckDBPyConnection,
    candidate_id: str,
    decision: str,
    source_id: str | None = None,
) -> str:
    """Accept or reject a candidate. Accepting writes the ``person_link``.

    Accepting needs ``source_id`` because the resulting link is a human assertion
    and every assertion in this system names who asserted it.
    """
    if decision not in ("accepted", "rejected"):
        raise ValueError(f"decision must be accepted or rejected, not {decision!r}")
    row = conn.execute(
        "SELECT left_person_id, right_person_id, method, recipe_id FROM match_candidate "
        "WHERE candidate_id = ?",
        [candidate_id],
    ).fetchone()
    if row is None:
        raise ValueError(f"no candidate with id {candidate_id}")
    left, right, method, recipe_id = row
    if decision == "accepted":
        if not source_id:
            raise ValueError(
                "accepting a candidate needs --source-id: a link must name who asserted it"
            )
        add_link(
            conn,
            left,
            right,
            source_id,
            method=f"accepted_{method}",
            confidence="asserted",
            source_record_id=recipe_id,
        )
    conn.execute(
        "UPDATE match_candidate SET decision = ? WHERE candidate_id = ?", [decision, candidate_id]
    )
    return decision
