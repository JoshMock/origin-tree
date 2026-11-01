"""Place identity: what a place *is*, and the join between two rows for one place.

The mirror of ``links.py`` plus the identifier half of ``identity.py``, for places
rather than people, and it exists because of a gap the catalog found rather than a
design preference. A GEDCOM place string ("Wilkes County, North Carolina") becomes a
``place`` row with a name and nothing else; a gazetteer entry becomes a different
``place`` row with coordinates and an id. Nothing joined them, and a place row could
not even state which external id it was known by, because the only field that could
carry one was inside an assertion.

Two things fix that, and they are deliberately different tables:

* ``place_identifier`` - what this row is known *as* in another system. Written by the
  adapters that know it (a Wikidata QID, an OpenHistoricalMap element id), so it is
  data, not a human decision.
* ``place_link`` / ``place_candidate`` - a claim that two rows are one place. A
  candidate is machine output; a link is a human decision, and only
  :func:`decide` writes one. Same rule as people: **a candidate is never a link**.

Two proposal strategies, both driven by a recipe under ``joins/place/`` exactly as the
person flow is driven by ``joins/identity/``:

* ``exact_identifier`` - two rows carrying the same identifier under one declared scheme,
  score 1.0. No threshold, so it needs no decision from anyone.
* ``scored`` - fuzzy names, overlapping validity windows, nearby coordinates. Its weights,
  gates and emit threshold are **the person rule's numbers, by Josh's decision (D7)**,
  reused rather than re-derived; ``joins/place/scored.yaml`` states each one, and
  ``tests/test_places.py`` pins them to the person values so a drift is caught rather than
  discovered later. The recipe also records the measured limitation of that reuse - it
  cannot join a record's free-text place to a gazetteer entry, because those names differ
  by an administrative hierarchy - which is the first thing to adjust.

Nothing here writes a link. Both strategies write ``place_candidate`` rows; ``decide`` is
the only thing that writes ``place_link``.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime
from itertools import combinations
from pathlib import Path

import duckdb

# Generic matching helpers, owned by identity.py and imported rather than copied: name
# normalisation, year extraction and great-circle distance are not person-specific, and a
# second copy would be a second thing to fix when one of them is wrong. They move to a
# shared module the moment a third consumer needs them, not before.
from .identity import _extract_year, _haversine_km, _name_similarity, load_recipe
from .ingest import _hash


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _require_place(conn: duckdb.DuckDBPyConnection, place_id: str) -> None:
    if conn.execute("SELECT 1 FROM place WHERE place_id = ?", [place_id]).fetchone() is None:
        raise ValueError(f"no place with id {place_id}")


def attach_identifier(
    conn: duckdb.DuckDBPyConnection,
    place_id: str,
    scheme: str,
    value: str,
    source_id: str,
) -> None:
    """Attach an external identifier to a place. Idempotent on (place, scheme, value).

    Refuses an empty scheme or value: an identifier row that says nothing is worse
    than a missing one, because it looks like the row is identified.

    The check is on three columns while the primary key is four, mirroring
    ``identity.attach_identifier`` for people exactly — so a second source asserting the
    same identifier is **dropped, not recorded as a second attestation**, and the row
    keeps whichever source got there first. That is the shipped behaviour, not an
    accident of this function: whether an identifier should carry every attesting source
    or only the first is a question for Josh (see the backlog), and changing it in one
    path while the other keeps the old rule would be worse than the divergence itself.
    """
    if not scheme or not value:
        raise ValueError("a place identifier needs both a scheme and a value")
    _require_place(conn, place_id)
    already = conn.execute(
        "SELECT 1 FROM place_identifier WHERE place_id = ? AND scheme = ? AND value = ?",
        [place_id, scheme, value],
    ).fetchone()
    if already is not None:
        return
    conn.execute(
        'INSERT INTO "place_identifier" (place_id, scheme, value, source_id, created_at) '
        "VALUES (?, ?, ?, ?, ?)",
        [place_id, scheme, value, source_id, _now()],
    )


def identifiers_for(conn: duckdb.DuckDBPyConnection, place_id: str) -> list[tuple[str, str, str]]:
    """Every external identifier on a place, as ``(scheme, value, source_id)``."""
    return conn.execute(
        "SELECT scheme, value, source_id FROM place_identifier "
        "WHERE place_id = ? ORDER BY scheme, value",
        [place_id],
    ).fetchall()


def add_link(
    conn: duckdb.DuckDBPyConnection,
    place_a: str,
    place_b: str,
    source_id: str,
    method: str = "manual_curated",
    confidence: str = "asserted",
    source_record_id: str | None = None,
) -> str:
    """Record that two place ids are the same place. Returns the link id.

    Idempotent: the id hashes the ordered pair plus the asserting source, so repeating
    the call inserts nothing new. Pairs are stored in ascending id order, so ``(A, B)``
    and ``(B, A)`` are one link and cannot both exist.
    """
    if place_a == place_b:
        raise ValueError("a place cannot be linked to itself")
    for pid in (place_a, place_b):
        _require_place(conn, pid)
    a, b = sorted((place_a, place_b))
    link_id = _hash("place_link", a, b, source_id)
    if conn.execute("SELECT 1 FROM place_link WHERE link_id = ?", [link_id]).fetchone() is not None:
        return link_id
    conn.execute(
        'INSERT INTO "place_link" (link_id, place_a_id, place_b_id, method, confidence, '
        "source_id, source_record_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [link_id, a, b, method, confidence, source_id, source_record_id, _now()],
    )
    return link_id


def links_for(conn: duckdb.DuckDBPyConnection, place_id: str) -> list[tuple[str, str, str]]:
    """Every place id linked to this one, as ``(other_id, method, confidence)``."""
    return conn.execute(
        """
        SELECT CASE WHEN place_a_id = ? THEN place_b_id ELSE place_a_id END,
               method, confidence
        FROM place_link
        WHERE place_a_id = ? OR place_b_id = ?
        ORDER BY method, 1
        """,
        [place_id, place_id, place_id],
    ).fetchall()


def _linked(conn: duckdb.DuckDBPyConnection, left: str, right: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM place_link WHERE place_a_id = ? AND place_b_id = ?", [left, right]
        ).fetchone()
        is not None
    )


def _pair_already_proposed(conn: duckdb.DuckDBPyConnection, left: str, right: str) -> bool:
    """True when this pair already carries a candidate, whatever recipe proposed it.

    Deliberately stricter than the candidate id: the id includes the recipe, so without this
    a second recipe would queue the same pair again - one row per recipe, for one question.
    There is a second reason, and it is the more important one: because this ignores the
    decision too, a pair a person REJECTED cannot come back through a different recipe. The
    person path solves only the id half of this; places solve both, and the difference is
    noted in the plan rather than left for someone to trip over.
    """
    row = conn.execute(
        "SELECT 1 FROM place_candidate WHERE (left_place_id = ? AND right_place_id = ?) "
        "OR (left_place_id = ? AND right_place_id = ?) LIMIT 1",
        [left, right, right, left],
    ).fetchone()
    return row is not None


def _candidate_exists(conn: duckdb.DuckDBPyConnection, candidate_id: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM place_candidate WHERE candidate_id = ?", [candidate_id]
        ).fetchone()
        is not None
    )


#: The recipes that ship. ``resolve_defaults`` runs them in this order, and the order is
#: the point: the deterministic pass first, so a pair whose sources already agree on an
#: identifier becomes a 1.0 candidate rather than a fuzzy one.
PLACE_RECIPES = (
    "joins/place/exact_identifier.yaml",
    "joins/place/scored.yaml",
)

#: The person rule's numbers, deliberately repeated rather than re-derived (Josh, D7:
#: "start with using the same as person rules"). identity.py owns its own copies; a test
#: asserts these equal them, so tuning one side without the other is caught rather than
#: drifting quietly into a different answer for the same idea.
DEFAULT_WEIGHTS = {"name": 0.5, "date": 0.3, "place": 0.2}
DEFAULT_THRESHOLDS = {"name_similarity": 0.85, "valid_window_years": 2, "coordinate_km": 25.0}
DEFAULT_EMIT = 0.7


def resolve(conn: duckdb.DuckDBPyConnection, recipe_path: str | Path) -> list[dict]:
    """Run a place recipe and store any new candidates. Returns only what was new.

    The mirror of ``identity.resolve`` for places: same contract, same guarantee that
    re-running is safe, same refusal to write anything but candidates.
    """
    recipe = load_recipe(recipe_path)
    recipe_id = recipe.get("id", Path(recipe_path).stem)
    strategy = recipe["strategy"]
    if strategy == "exact_identifier":
        return _resolve_exact(conn, recipe, recipe_id)
    if strategy == "scored":
        return _resolve_scored(conn, recipe, recipe_id)
    raise ValueError(f"unsupported strategy {strategy!r}")


def resolve_defaults(conn: duckdb.DuckDBPyConnection, root: str | Path = ".") -> list[dict]:
    """Run every shipped place recipe, deterministic first. Returns all new candidates.

    This is what ``place-candidates --propose`` runs. The recipes are read from disk rather
    than computed in code, so tuning place matching stays a data change - the same rule the
    source catalog lives by.
    """
    proposed: list[dict] = []
    for relative in PLACE_RECIPES:
        proposed.extend(resolve(conn, Path(root) / relative))
    return proposed


def _resolve_exact(conn: duckdb.DuckDBPyConnection, recipe: dict, recipe_id: str) -> list[dict]:
    """Deterministic path: a shared identifier under a declared scheme.

    ``recipe["schemes"]`` names the identifier systems whose values are unique across
    datasets, and each scheme has to earn that claim: a scheme scoped to one file (a GEDCOM
    xref) would propose strangers as the same place.
    """
    score = float(recipe.get("score", 1.0))
    proposed: list[dict] = []
    for scheme in recipe.get("schemes", []):
        rows = conn.execute(
            "SELECT value, place_id FROM place_identifier WHERE scheme = ? ORDER BY value, place_id",
            [scheme],
        ).fetchall()
        by_value: dict[str, set[str]] = {}
        for value, place_id in rows:
            by_value.setdefault(value, set()).add(place_id)
        for value, place_ids in sorted(by_value.items()):
            for left, right in combinations(sorted(place_ids), 2):
                row = _propose(
                    conn,
                    left,
                    right,
                    score=score,
                    method="exact_identifier",
                    evidence=f"both carry {scheme} {value}",
                    recipe_id=recipe_id,
                )
                if row is not None:
                    proposed.append(row)
    return proposed


def _resolve_scored(conn: duckdb.DuckDBPyConnection, recipe: dict, recipe_id: str) -> list[dict]:
    """Fuzzy matching on names, validity windows and coordinates. Every pair is scored.

    The posture is the person rule's, and it is precision-first: every present signal must
    pass its own gate, each signal's score falls to zero at its gate boundary, and the
    combined score must clear the emit threshold. A pair that only just qualifies adds
    almost nothing, so near-misses stay unproposed instead of filling the review queue.
    """
    thresholds = {**DEFAULT_THRESHOLDS, **recipe.get("thresholds", {})}
    weights = {**DEFAULT_WEIGHTS, **recipe.get("weights", {})}
    emit_threshold = float(recipe.get("emit_threshold", DEFAULT_EMIT))

    rows = [
        {
            "place_id": place_id,
            "name": name,
            "valid_from": valid_from,
            "valid_to": valid_to,
            "latitude": latitude,
            "longitude": longitude,
        }
        for place_id, name, valid_from, valid_to, latitude, longitude in conn.execute(
            "SELECT place_id, name, valid_from, valid_to, latitude, longitude FROM place "
            "ORDER BY place_id"
        ).fetchall()
    ]

    proposed: list[dict] = []
    for left, right in combinations(rows, 2):
        result = _score_pair(left, right, weights, thresholds)
        if result is None:
            continue
        combined, matched, missing = result
        if combined < emit_threshold:
            continue
        evidence_parts = ["scored match: " + ", ".join(matched)]
        if missing:
            evidence_parts.append("skipped signals: " + ", ".join(missing))
        row = _propose(
            conn,
            left["place_id"],
            right["place_id"],
            score=round(combined, 6),
            method="scored",
            evidence="; ".join(evidence_parts),
            recipe_id=recipe_id,
        )
        if row is not None:
            proposed.append(row)
    return proposed


def _score_pair(
    left: dict, right: dict, weights: dict[str, float], thresholds: dict[str, float]
) -> tuple[float, list[str], list[str]] | None:
    """Score one pair of places. Returns (score, matched, missing) or None.

    None means no usable signal at all, or a present signal failed its gate. The place
    analogue of ``identity._score_pair``; the one difference that matters is the date
    signal, which is the distance between two validity windows rather than between two
    dates, because a place has a window where a person has a birth date.
    """
    name_sim = _name_similarity(left["name"], right["name"])
    window_gap = _window_gap_years(left, right)
    coordinates_km = _coordinate_km(left, right)

    available: dict[str, tuple[float, float, bool]] = {}
    matched: list[str] = []
    missing: list[str] = []

    if name_sim is not None:
        gate = name_sim >= thresholds["name_similarity"]
        available["name"] = (weights["name"], name_sim, gate)
        if gate:
            matched.append(f"name_sim={name_sim:.3f}")
    else:
        missing.append("name")

    if window_gap is not None:
        gate = window_gap <= thresholds["valid_window_years"]
        available["date"] = (weights["date"], float(window_gap), gate)
        if gate:
            matched.append(f"window_gap={window_gap}y")
    else:
        missing.append("date")

    if coordinates_km is not None:
        gate = coordinates_km <= thresholds["coordinate_km"]
        available["place"] = (weights["place"], coordinates_km, gate)
        if gate:
            matched.append(f"place_km={coordinates_km:.1f}")
    else:
        missing.append("place")

    if not available or not all(gate for _w, _v, gate in available.values()):
        return None

    total_weight = sum(w for w, _v, _g in available.values())
    weighted_sum = sum(
        w * _signal_score(key, value, thresholds) for key, (w, value, _g) in available.items()
    )
    return weighted_sum / total_weight, matched, missing


def _signal_score(key: str, value: float, thresholds: dict[str, float]) -> float:
    """Map a raw signal onto [0, 1] for the weighted average.

    Name similarity is already in [0, 1]. The date and coordinate signals fall linearly from
    1.0 at a perfect match to 0.0 at the gate, so clearing a gate barely contributes
    anything: the gates decide which signals count, the emit threshold decides whether the
    combination is worth a human's attention.
    """
    if key == "name":
        return value
    if key == "date":
        max_years = thresholds["valid_window_years"]
        return max(0.0, 1.0 - value / max_years) if max_years else 1.0
    if key == "place":
        max_km = thresholds["coordinate_km"]
        return max(0.0, 1.0 - value / max_km) if max_km else 1.0
    return 0.0


def _window_gap_years(left: dict, right: dict) -> int | None:
    """Years between two validity windows: 0 when they overlap, else the nearest-end gap.

    None when either row carries no year at all - an absence of evidence, which skips the
    signal rather than failing it. An open end is treated as unbounded rather than missing,
    because "existed from 1778" and "existed until 1801" are both claims, and discarding them
    would throw away the one date signal a historical place usually has.
    """
    left_from, left_to = _extract_year(left["valid_from"]), _extract_year(left["valid_to"])
    right_from, right_to = _extract_year(right["valid_from"]), _extract_year(right["valid_to"])
    if left_from is None and left_to is None:
        return None
    if right_from is None and right_to is None:
        return None

    left_low = left_from if left_from is not None else -math.inf
    left_high = left_to if left_to is not None else math.inf
    right_low = right_from if right_from is not None else -math.inf
    right_high = right_to if right_to is not None else math.inf
    if left_high >= right_low and right_high >= left_low:
        return 0
    gap = right_low - left_high if left_high < right_low else left_low - right_high
    return int(abs(gap))


def _coordinate_km(left: dict, right: dict) -> float | None:
    """Great-circle distance between two place rows, None when either lacks coordinates."""
    if None in (left["latitude"], left["longitude"], right["latitude"], right["longitude"]):
        return None
    return _haversine_km(
        float(left["latitude"]),
        float(left["longitude"]),
        float(right["latitude"]),
        float(right["longitude"]),
    )


def _propose(
    conn: duckdb.DuckDBPyConnection,
    left: str,
    right: str,
    *,
    score: float,
    method: str,
    evidence: str,
    recipe_id: str,
) -> dict | None:
    """Write one candidate, or return None if the pair is already linked or proposed.

    Idempotence and the rule that a rejection is never resurrected both live here, so no
    strategy can forget them: a pair already linked, or already carrying a candidate in any
    decision state, is left exactly as it is.
    """
    a, b = sorted((left, right))
    if a == b or _linked(conn, a, b):
        return None
    if not evidence:
        raise ValueError("a candidate must say why it exists; evidence cannot be empty")
    if _pair_already_proposed(conn, a, b):
        return None
    candidate_id = _hash("place_candidate", a, b, recipe_id)
    if _candidate_exists(conn, candidate_id):
        return None
    conn.execute(
        'INSERT INTO "place_candidate" (candidate_id, left_place_id, right_place_id, '
        "score, method, evidence, recipe_id, decision, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [candidate_id, a, b, score, method, evidence, recipe_id, "pending", _now()],
    )
    return {
        "candidate_id": candidate_id,
        "left_place_id": a,
        "right_place_id": b,
        "score": score,
        "method": method,
        "evidence": evidence,
        "recipe_id": recipe_id,
    }


def list_candidates(
    conn: duckdb.DuckDBPyConnection, decision: str | None = "pending"
) -> list[tuple]:
    """Place candidates with both names resolved. ``decision=None`` returns everything."""
    sql = (
        "SELECT c.candidate_id, c.left_place_id, lp.name, c.right_place_id, rp.name, "
        "c.score, c.method, c.evidence, c.decision "
        "FROM place_candidate c "
        "LEFT JOIN place lp ON lp.place_id = c.left_place_id "
        "LEFT JOIN place rp ON rp.place_id = c.right_place_id "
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
    """Accept or reject a place candidate. Accepting writes the ``place_link``.

    Accepting needs ``source_id`` because the resulting link is a human assertion, and
    every assertion in this system names who asserted it. Rejecting keeps the row and
    records the decision, so the proposal is not resurrected by the next run.
    """
    if decision not in ("accepted", "rejected"):
        raise ValueError(f"decision must be accepted or rejected, not {decision!r}")
    row = conn.execute(
        "SELECT left_place_id, right_place_id, method, recipe_id FROM place_candidate "
        "WHERE candidate_id = ?",
        [candidate_id],
    ).fetchone()
    if row is None:
        raise ValueError(f"no place candidate with id {candidate_id}")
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
        "UPDATE place_candidate SET decision = ? WHERE candidate_id = ?", [decision, candidate_id]
    )
    return decision
