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

``query_endpoint``
    Answers only when asked a question: a bare request is refused, and a real query gets
    records. Overpass answers 400 to a bare request and 200 JSON to a query, TNA Discovery
    answers 400 to a bare GET and 200 JSON to a search term, and Internet Archive's scrape API
    answers 400 "Missing query". This is a distinct type rather than a note on ``api`` because
    the difference decides what the nightly probe can learn: a bare response from one of these
    proves nothing in either direction, so the probe records it ``unchecked`` and the source
    ``unknown``. It is the honest way to declare an endpoint that refuses to answer out of turn -
    the alternative was parking the URL in a comment, where no machine could reach it.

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
without parsing prose. Adding a type is a deliberate act: extend the tuple, say here what it
means, and give the manifest that needs it a reason.

Two types answer a querying program - ``api`` and ``query_endpoint`` - and a manifest may declare
at most one of them, because an adapter queries one endpoint: with two, which one ``query_url``
returns would depend on list order, and that is how the OHM manifest lost its second ``api`` URL.

Nothing here reads the network or the catalog. A manifest is a description, and this module only
says what its words mean.

The rules a manifest must satisfy are declared on the models below, so a quality gate runs the
model instead of re-implementing the rule. A rule about one field is a field type; a rule about
two is a validator. Only the fields a rule reads are modelled, and ``extra="allow"`` lets the
rest through, so each gate validates the model that carries its rule and no other.
"""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal, get_args
from urllib.parse import urlsplit

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationInfo,
    field_validator,
    model_validator,
)

from .query import _LABELS

#: The closed set of URL kinds, declared once as a ``Literal`` so the runtime accessor below
#: and the Pydantic manifest model cannot disagree about what a type is. See the module
#: docstring for what each one promises.
UrlType = Literal["api", "query_endpoint", "download", "landing_page"]
URL_TYPES = get_args(UrlType)

#: The kinds a program can query. At most one may appear in a manifest.
QUERY_TYPES = ("api", "query_endpoint")

#: The keys every URL entry declares.
URL_KEYS = ("url", "type")

#: The licence statuses a manifest may state. A ``Literal`` so a typo is a type error.
LicenceStatus = Literal["open", "restricted", "needs-check"]

#: The keys ``src/genealogy/search.py`` reads out of a manifest's ``search:`` block. A
#: missing key is a KeyError after the network request, which is the expensive place to
#: find out; the contract is cheap to state and cheap to check at commit time.
SEARCH_CONTRACT_KEYS = ("url", "params", "results_path", "record_kind", "fields")

#: Placeholders the engine substitutes. Anything else survives into the request and the API
#: answers a well-formed envelope with zero results, which reads as "no mentions".
SEARCH_PLACEHOLDERS = ("{name}", "{row_cap}", "{year_start}", "{year_end}")

#: A string that is present and not only whitespace. The manifest readers use the value, so a
#: blank id or title has to fail where it is declared rather than somewhere downstream.
NonEmptyStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class UrlEntry(BaseModel):
    """One ``acquisition.urls`` entry: a URL and the kind of thing that answers it."""

    model_config = ConfigDict(extra="forbid")

    url: str
    type: UrlType

    @field_validator("url")
    @classmethod
    def _http_only(cls, value: str) -> str:
        if urlsplit(value).scheme not in ("http", "https"):
            raise ValueError(f"no http(s) url: {value!r}")
        return value


class Acquisition(BaseModel):
    """How the project reaches a source: the method, the URLs the probe checks, and why.

    ``urls`` is optional so a rule that reads only ``method`` can run against a manifest
    that declares no URLs; the well-formed gate requires the key to be present, because a
    manifest missing it is invisible to the nightly probe.
    """

    model_config = ConfigDict(extra="allow")

    method: NonEmptyStr
    urls: list[UrlEntry] | None = None
    note: str | None = None

    @model_validator(mode="after")
    def _an_empty_list_states_why(self) -> Acquisition:
        if self.urls == [] and not str(self.note or "").strip():
            raise ValueError(
                "acquisition.urls is empty and nothing says why. Add acquisition.note "
                "explaining that the records are not reachable at a URL, or the empty list "
                "reads as an unfinished entry"
            )
        return self

    @model_validator(mode="after")
    def _urls_are_bare_endpoints(self) -> Acquisition:
        for entry in self.urls or []:
            if any(marker in entry.url for marker in ("{", "}", "<", ">")):
                raise ValueError(
                    f"{entry.url!r} is a URL template. The probe sends a bare request and a "
                    "parameterised URL answers 400, so the source would be reported dead. "
                    "Declare the bare endpoint and keep the template in a comment or the adapter"
                )
        return self

    @model_validator(mode="after")
    def _at_most_one_queryable_url(self) -> Acquisition:
        # Shared with the accessor that has to choose, so the rule is stated once.
        ambiguous = _ambiguous_query([entry.model_dump() for entry in self.urls or []])
        if ambiguous:
            raise ValueError(ambiguous)
        return self


class SearchFields(BaseModel):
    """The result fields the engine reads: the source's own key and a title to cite it by."""

    model_config = ConfigDict(extra="allow")

    record_key: str | None = None
    title: str | None = None
    url: str | None = None


class SearchBlock(BaseModel):
    """The contract the generic search engine needs from a manifest's ``search:`` block.

    ``src/genealogy/search.py`` is generic on purpose: adding a source is a data change. The
    price is that a manifest missing one key fails at run time, mid-request, with a KeyError
    that names nothing useful. Declaring the contract here means the failure happens when the
    manifest is read, not after the network call.

    A form-driven source (FreeBMD posts a multipart form and parses HTML) declares
    ``form_url`` instead of ``url`` and has its own adapter; the generic engine never reads
    it, so the contract does not apply.
    """

    model_config = ConfigDict(extra="allow")

    url: str | None = None
    form_url: str | None = None
    params: dict[str, Any] | None = None
    results_path: str | None = None
    record_kind: str | None = None
    fields: SearchFields | None = None
    url_template: str | None = None
    response_format: str | None = None

    @model_validator(mode="after")
    def _declares_the_engine_contract(self) -> SearchBlock:
        if self.form_url is not None:
            return self
        missing = [
            key
            for key, present in (
                ("url", bool(str(self.url or "").strip())),
                ("params", bool(self.params)),
                ("results_path", bool(str(self.results_path or "").strip())),
                ("record_kind", bool(str(self.record_kind or "").strip())),
                ("fields", self.fields is not None),
            )
            if not present
        ]
        if missing:
            raise ValueError(
                f"search block is missing {', '.join(missing)}. The generic engine reads "
                f"{', '.join(SEARCH_CONTRACT_KEYS)}; a manifest without them fails at run "
                "time with a KeyError instead of here"
            )
        fields = self.fields
        assert fields is not None  # the missing-fields branch above already raised
        for key in ("record_key", "title"):
            if not str(getattr(fields, key) or "").strip():
                raise ValueError(
                    f"search.fields.{key} is missing; every record needs the source's own "
                    "identifier and a title to cite it by"
                )
        # A citation needs a link. Either the source hands one back per result (``fields.url``)
        # or the manifest builds one from a field (``search.url_template``).
        if not str(fields.url or "").strip() and not str(self.url_template or "").strip():
            raise ValueError(
                "search declares neither fields.url nor search.url_template. A mention the "
                "reader cannot click is not a citation; declare one"
            )
        for name, value in (self.params or {}).items():
            text = value if isinstance(value, str) else " ".join(str(v) for v in value or [])
            for placeholder in re.findall(r"\{[a-z_]+\}", text):
                if placeholder not in SEARCH_PLACEHOLDERS:
                    raise ValueError(
                        f"search.params.{name} uses {placeholder}, which the engine does not "
                        f"substitute. Allowed: {', '.join(SEARCH_PLACEHOLDERS)}. An unfilled "
                        "placeholder is sent literally and the API answers zero results"
                    )
        # response_format is optional (defaults to json) but if declared must be one the
        # engine reads; a typo survives into the request and raises at run time.
        if self.response_format is not None and str(self.response_format).strip().lower() not in (
            "json",
            "sru",
        ):
            raise ValueError(
                f"search.response_format is {self.response_format!r}; the engine reads 'json' "
                "or 'sru'. A value the engine does not recognise raises at run time"
            )
        return self


class SearchRef(BaseModel):
    """The part of a ``search:`` block the machine-interface and mention rules read.

    A loose reference rather than the engine contract: the machine-interface rule only needs
    to know whether the block declares a queryable ``url``, and the mention rule reads
    ``endpoint``. The full contract lives on ``SearchBlock``, which the search gate runs.
    """

    model_config = ConfigDict(extra="allow")

    url: str | None = None
    endpoint: str | None = None


class Licence(BaseModel):
    """The terms a source is used under, as the provider documents them."""

    model_config = ConfigDict(extra="allow")

    status: LicenceStatus
    note: str | None = None


#: Ways a note can say the provider publishes no licence, as opposed to paraphrasing one.
_NO_LICENCE = re.compile(
    r"\b(?:no (?:explicit )?licen[cs]e|not (?:stated|published)|none (?:stated|published)"
    r"|unpublished|unstated|absent|missing)\b",
    re.I,
)


class NewLicence(Licence):
    """A licence a branch adds: a ``needs-check`` status must quote the evidence for it.

    ``needs-check`` means a person must look before the source is trusted; a note that only
    paraphrases gives that person nothing to check against. The rule applies to manifests a
    branch adds, not the ones already catalogued, because rewriting settled entries is a
    separate, reviewed change.
    """

    @model_validator(mode="after")
    def _cites_evidence(self) -> NewLicence:
        if self.status != "needs-check":
            return self
        note = " ".join(str(self.note or "").split())
        if note.startswith(('"', "'", "\u201c")) or _NO_LICENCE.search(note):
            return self
        raise ValueError(
            "licence.status is needs-check but licence.note neither quotes the licence nor "
            "says it is absent. Quote a short excerpt of the terms you fetched, or state in "
            "words that the provider publishes none"
        )


class SchemaBlock(BaseModel):
    """The ``schema:`` fields a declared rule reads."""

    model_config = ConfigDict(extra="allow")

    mention_predicate: str | None = None


class MentionRule(BaseModel):
    """What a manifest's ``mention_predicate`` claims, and whether the report can label it.

    A predicate the renderer has no label for still prints, so the failure is quiet: a
    source's hits would appear under their raw predicate instead of in the section that tells
    the reader what they are. Worse, a typo in ``name_lead`` would put unreviewed name matches
    back among the citations. The allowed set is read from the renderer's own label table
    rather than repeated here, so adding a predicate means adding it where it is rendered.
    """

    model_config = ConfigDict(extra="allow")

    # ``schema`` is a reserved attribute on ``BaseModel``, so the field is named for the
    # code and aliased to the manifest key.
    schema_block: SchemaBlock | None = Field(default=None, alias="schema")
    search: SearchRef | None = None

    @model_validator(mode="after")
    def _predicate_renders(self) -> MentionRule:
        declared = self.schema_block.mention_predicate if self.schema_block else None
        if declared is None:
            return self
        if declared not in _LABELS:
            allowed = ", ".join(sorted(_LABELS))
            raise ValueError(
                f"mention_predicate {declared!r} has no label in genealogy.query._LABELS, so "
                f"the report cannot say what the claim is. Known predicates: {allowed}"
            )
        if declared == "mentioned_in" and self.search and self.search.endpoint:
            raise ValueError(
                "this manifest is served by the generic search engine (it declares "
                "search.endpoint) and also declares 'mentioned_in'. The engine matches a name "
                "in the source's index without reading the record, so its hits are name leads - "
                "declare 'name_lead', or give the source a purpose-built adapter that reads the "
                "record the way FreeBMD and Chronicling America do"
            )
        return self


class ManifestIdentity(BaseModel):
    """The manifest's ``id``, checked against the file that carries it.

    The CLI addresses a source by id and a reader finds the file by name; when the two
    disagree, searching for the id does not find the manifest that carries it. The filename is
    not part of the manifest, so it arrives through the validation context; a caller that does
    not know the filename skips the comparison.
    """

    model_config = ConfigDict(extra="allow")

    id: NonEmptyStr

    @model_validator(mode="after")
    def _id_matches_filename(self, info: ValidationInfo) -> ManifestIdentity:
        filename = (info.context or {}).get("filename")
        if filename is None:
            return self
        expected = str(filename).replace("-", "_")
        if self.id != expected:
            raise ValueError(
                f"id is {self.id!r} but the filename implies {expected!r}. The id must match "
                "the filename with hyphens replaced by underscores so a lookup by id finds "
                "the manifest"
            )
        return self


class WellFormedManifest(BaseModel):
    """Every field the tooling reads, so a manifest missing one fails at commit time.

    A manifest missing ``acquisition.urls`` is invisible to the nightly probe, so a dead source
    would keep a healthy badge: the silent failure the probe exists to prevent, arriving through
    the manifest instead of the network. ``urls: []`` is allowed, because some records really
    are only readable in a reading room; it requires ``acquisition.note`` explaining why, which
    ``Acquisition`` enforces.
    """

    model_config = ConfigDict(extra="allow")

    id: NonEmptyStr
    title: NonEmptyStr
    kind: NonEmptyStr
    provider: NonEmptyStr
    acquisition: Acquisition
    licence: Licence

    @model_validator(mode="after")
    def _declares_acquisition_urls(self) -> WellFormedManifest:
        if self.acquisition.urls is None:
            raise ValueError(
                "acquisition.urls is missing. Declare the URLs the probe should check, or "
                "urls: [] plus an acquisition.note saying why nothing is checkable"
            )
        return self


class SourceManifest(BaseModel):
    """The manifest fields the machine-interface rule reads.

    ``acquisition.method`` says how this project reaches a source, and a URL's ``type`` says
    what answers. An ``api`` or ``query_endpoint`` entry promises a program structured records,
    while a ``landing_page`` is a page for a person; a ``search:`` block is the generic
    engine's queryable endpoint. A manifest declaring ``method: api`` beside none of those
    contradicts itself.
    """

    model_config = ConfigDict(extra="allow")

    acquisition: Acquisition
    search: SearchRef | None = None

    @model_validator(mode="after")
    def _api_declares_a_machine_interface(self) -> SourceManifest:
        if self.acquisition.method != "api":
            return self
        if any(entry.type in QUERY_TYPES for entry in self.acquisition.urls or []):
            return self
        if self.search and self.search.url:
            return self
        declared = (
            ", ".join(sorted({entry.type for entry in self.acquisition.urls or []})) or "none"
        )
        raise ValueError(
            "acquisition.method is api but the manifest declares no machine interface "
            f"(the urls it declares are: {declared}). An api source promises a program "
            "structured records; declare a queryable url with type api or query_endpoint, "
            "or declare the method a person really uses (manual)"
        )


#: Words for machine harvesting. Paired with a prohibition below, because either half alone
#: says nothing: "no" opens half the clauses of a terms-of-use page, and "scraping" appears in
#: the clauses that allow it as readily as in the ones that ban it.
_HARVESTING = r"(?:scrap\w*|crawl\w*|harvest\w*|mass[- ]download\w*)"

#: A prohibition on harvesting, in the orders English puts it: "No unauthorized mass
#: downloading or scraping into any format", and "mass downloading ... is not permitted".
#: Only verbs that assert a prohibition are listed, never bare "not", because a note may say
#: "could not be crawled" about a probe rather than about the terms. "unauthorized" is
#: deliberately absent too: it opens a sentence that refuses harvesting and one that grants it
#: with a key, while "No unauthorized ..." is caught by the "no" in front of it.
_PROHIBITS_HARVESTING = re.compile(
    rf"\b(?:no|never|without|must not|may not|cannot|shall not"
    rf"|do(?:es|did)? not|prohibit\w*|forbid\w*|forbidden|ban\w*)"
    rf"\s+(?:\w+\s+){{0,3}}{_HARVESTING}\b"
    rf"|\b{_HARVESTING}\b(?:\s+\w+){{0,4}}\s+(?:is|are|may be|was|were|must be)\s+"
    rf"(?:not\s+(?:permitted|allowed)|prohibited|forbidden|banned|restricted)",
    re.I,
)

#: The same words read the other way: "the terms do not prohibit crawling" grants what the
#: pattern above refuses, and the two share every word they match on. Removed before that
#: pattern runs so permission is never reported as a prohibition.
_PERMITS_HARVESTING = re.compile(
    r"\b(?:do|does|did)\s+not\s+(?:prohibit|forbid|ban)\w*"
    r"|\b(?:do|does|did) n't\s+(?:prohibit|forbid|ban)\w*"
    r"|\bnot\s+(?:prohibited|forbidden|banned)\b",
    re.I,
)


class NewSourceManifest(SourceManifest):
    """A manifest a branch adds must not quote terms its own declared method breaches.

    ``licence`` says what may be done with a source; ``acquisition.method`` says how this
    project reaches it, and the second can contradict the first with every URL still
    answering. Two collections whose terms state "no mass downloading or scraping into any
    format" were catalogued with ``method: scrape`` in one week's discovery run.

    Only manifests a branch adds are held to the rule, so a check written after the catalog
    was built cannot retroactively re-judge a settled entry; correcting one is a separate,
    reviewed change.
    """

    licence: Licence | None = None

    @model_validator(mode="after")
    def _scrape_declaration_honours_its_terms(self) -> NewSourceManifest:
        if self.acquisition.method != "scrape":
            return self
        note = " ".join(str((self.licence.note if self.licence else "") or "").split())
        if not _PROHIBITS_HARVESTING.search(_PERMITS_HARVESTING.sub("", note)):
            return self
        raise ValueError(
            "acquisition.method is scrape but licence.note quotes terms that forbid "
            "harvesting. The terms govern over what a request gets away with: declare "
            "method: manual and say in the manifest's own comment why the records are read "
            "by a person, or quote the permission that makes scraping lawful"
        )


def urls_of(manifest: dict) -> list[dict]:
    """The manifest's URL entries, validated. Returns ``[]`` for a declared empty list.

    Strict about the shape because every reader downstream branches on ``type``: a bare string
    or an unknown type would reach an adapter as a truthy object and fail somewhere far from the
    manifest that caused it. The failure belongs at the manifest.

    ``urls: []`` is legal and returns ``[]``; ``acquisition.note`` is what explains it, and the
    quality gate checks that pairing, not this function.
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


def _ambiguous_query(entries: list[dict]) -> str | None:
    """The refusal sentence for a manifest declaring two queryable URLs, or ``None``.

    One message, used by both the accessor that has to choose and the quality gate that has to say
    so before a commit - the rule is one rule.
    """
    queryable = [e for e in entries if e["type"] in QUERY_TYPES]
    if len(queryable) < 2:
        return None
    declared = ", ".join(f"{e['type']} {e['url']}" for e in queryable)
    return (
        f"manifest declares {len(queryable)} queryable URLs ({declared}); a manifest declares "
        "one, because an adapter queries one endpoint and which it got would depend on order"
    )


def query_url(manifest: dict) -> str:
    """The URL a program should query, or a refusal that names what the manifest declares.

    Either of the two queryable types qualifies (``api``, ``query_endpoint``); they differ in what
    a *bare* request to them proves, which is the probe's business, not a caller's. One endpoint
    per manifest, so the answer never depends on list order.

    No fallback to the first URL: falling back to a landing page is how a source gets an adapter
    that "works" by fetching HTML and finding nothing. If the manifest has no queryable URL, the
    adapter cannot run, and saying so is the honest outcome.
    """
    entries = urls_of(manifest)
    if not entries:
        raise ValueError("manifest declares no acquisition URLs")
    ambiguous = _ambiguous_query(entries)
    if ambiguous:
        raise ValueError(ambiguous)
    queryable = [e for e in entries if e["type"] in QUERY_TYPES]
    if not queryable:
        declared = ", ".join(f"{e['type']} {e['url']}" for e in entries)
        raise ValueError(f"manifest declares no queryable URL; it declares: {declared}")
    return queryable[0]["url"]


def problems(manifest: dict) -> list[str]:
    """What is wrong with the URL list, as sentences a person can act on. Empty means fine.

    A manifest with no queryable URL is not a problem - plenty of sources are read by a person -
    so only the ambiguous case is reported here.
    """
    try:
        entries = urls_of(manifest)
    except ValueError as exc:
        return [str(exc)]
    ambiguous = _ambiguous_query(entries)
    return [ambiguous] if ambiguous else []
