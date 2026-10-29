"""What a manifest's URL list means, defined once.

``acquisition.urls`` used to be a list of bare strings, and that left every reader to guess
whether a URL answered a program or a person. The catalog called the GLO records host an ``api``
source and the nightly probe gave it a healthy badge for answering 200 - but the URL it declares
is a search page for humans, and there is no machine-readable endpoint behind it at all. The
badge was true and the claim beside it was false.

So each entry now says what it is:

``api``
    Answers a program with structured records. It may need parameters to return JSON (loc.gov
    does), and it may refuse a bare request without a key (Europeana answers 400), but a program
    that asks correctly gets records back.

``download``
    Serves files for bulk retrieval: a single archive or a directory of them. A program fetches
    it whole rather than querying it.

``landing_page``
    A page written for a person. It may be a search form, a holdings description, or a portal
    whose real data lives somewhere else. This is the type that used to be invisible, and it is
    the one that matters most: a 200 here proves the page exists and says nothing about whether
    any record can be read.

The set is closed on purpose. A free-text field would collect "search page", "API", "api" and
"endpoint" for the same thing, and the whole point is that a consumer can branch on the value
without parsing prose. Adding a fourth type is a deliberate act: extend the tuple, say here what
it means, and give the manifest that needs it a reason.

Nothing here reads the network or the catalog. A manifest is a description, and this module only
says what its words mean.
"""

from __future__ import annotations

from urllib.parse import urlsplit

#: The closed set of URL kinds. See the module docstring for what each one promises.
URL_TYPES = ("api", "download", "landing_page")

#: The keys every URL entry declares.
URL_KEYS = ("url", "type")


def urls_of(manifest: dict) -> list[dict]:
    """The manifest's URL entries, validated. Returns ``[]`` for a declared empty list.

    Strict about the shape because every reader downstream branches on ``type``: a bare string
    or an unknown type would reach an adapter as a truthy object and fail somewhere far from the
    manifest that caused it. The failure belongs at the manifest.

    ``urls: []`` is legal and returns ``[]``; ``acquisition.note`` is what explains it, and the
    guardrail checks that pairing, not this function.
    """
    acquisition = manifest.get("acquisition")
    if not isinstance(acquisition, dict):
        raise ValueError("manifest has no acquisition block")
    if "urls" not in acquisition:
        raise ValueError("acquisition.urls is missing")
    raw = acquisition["urls"]
    if not isinstance(raw, list):
        raise ValueError(f"acquisition.urls is a {type(raw).__name__}; it is a list")
    entries = []
    for entry in raw:
        if not isinstance(entry, dict):
            raise ValueError(
                f"acquisition.urls holds {entry!r}; each entry is a mapping with url and type"
            )
        unknown = set(entry) - set(URL_KEYS)
        if unknown:
            raise ValueError(
                f"acquisition.urls entry {entry!r} has unknown keys: {sorted(unknown)}"
            )
        url = entry.get("url")
        kind = entry.get("type")
        if not isinstance(url, str) or urlsplit(url).scheme not in ("http", "https"):
            raise ValueError(f"acquisition.urls entry has no http(s) url: {entry!r}")
        if kind not in URL_TYPES:
            raise ValueError(
                f"acquisition.urls entry {url} declares type {kind!r}; "
                f"it is one of {', '.join(URL_TYPES)}"
            )
        entries.append({"url": url, "type": kind})
    return entries


def api_url(manifest: dict) -> str:
    """The URL a program should query, or a refusal that names what the manifest does declare.

    No fallback to the first URL: falling back to a landing page is how a source gets an adapter
    that "works" by fetching HTML and finding nothing. If the manifest has no ``api`` URL, the
    adapter cannot run, and saying so is the honest outcome.
    """
    entries = urls_of(manifest)
    for entry in entries:
        if entry["type"] == "api":
            return entry["url"]
    if not entries:
        raise ValueError("manifest declares no acquisition URLs")
    declared = ", ".join(f"{e['type']} {e['url']}" for e in entries)
    raise ValueError(f"manifest declares no api URL; it declares: {declared}")


def problems(manifest: dict) -> list[str]:
    """What is wrong with the URL list, as sentences a person can act on. Empty means fine."""
    try:
        urls_of(manifest)
    except ValueError as exc:
        return [str(exc)]
    return []
