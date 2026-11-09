# Source freshness

Checked 2026-11-09T16:18:29.411808+00:00 - **67 sources: 57 ok, 4 failed, 6 unknown**.

## failed (4)

- **arolsen_archives** (needs-check) - `https://collections.arolsen-archives.org/en/search/` - ConnectionResetError: [Errno 104] Connection reset by peer
- **castle_garden** (needs-check) - `http://www.castlegarden.org/` - URLError: <urlopen error timed out>
- **ireland_census** (needs-check) - `http://www.census.nationalarchives.ie/search/` - URLError: <urlopen error timed out>
- **missouri_digital_heritage** (needs-check) - `https://www.sos.mo.gov/mdh/` - TimeoutError: The read operation timed out

## unknown (6)

- **national_archives_discovery** (needs-check) - `https://discovery.nationalarchives.gov.uk/API/search/records` - HTTP 400 (not bare-checkable: the manifest types this url `query_endpoint`, and such an endpoint answers only to a query)
- **openhistoricalmap** (open) - `https://overpass-api.openhistoricalmap.org/api/interpreter` - HTTP 400 (not bare-checkable: the manifest types this url `query_endpoint`, and such an endpoint answers only to a query)
- **vermont_cemetery_records** (needs-check) - no URLs declared; nothing to probe
- **vermont_land_records** (needs-check) - no URLs declared; nothing to probe
- **vermont_state_archives** (needs-check) - no URLs declared; nothing to probe
- **vermont_vital_records_index** (needs-check) - no URLs declared; nothing to probe

---

`unknown` means the probe could not test the source: it declares no URLs - a manual-only source whose records are looked up in person - or a declared URL came back `unchecked`, a 400 from an endpoint the manifest itself types `query_endpoint` and a bare request cannot query. Neither has been shown to work, only shown to be untestable this way.
