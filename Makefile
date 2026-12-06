.PHONY: demo demo-online test check fetch-demo-data clean help

DEMO_DB := .cache/demo/demo.duckdb
# demo-online gets its own database. Sharing one meant the networked beats wrote
# newspaper rows into the offline demo's database, so the "offline" report.md
# silently gained 38 citations whenever demo-online had run first - a clean
# clone and a used tree then produced different committed artifacts.
DEMO_ONLINE_DB := .cache/demo/demo-online.duckdb
DEMO_GED := .cache/demo/waugh.ged
DEMO_URL := https://raw.githubusercontent.com/R-Computing-Lab/tidygedcom/refs/heads/main/inst/extdata/waugh.ged
DEMO_SHA256 := 70f0cbd8b3dacf29fe528671e1772dd06f82d890fc9bba9f0935cdcce69fa8ba
DEMO_SUBJECT_QUERY := SELECT subject_id FROM assertion GROUP BY subject_id ORDER BY count(*) DESC, subject_id LIMIT 1
DEMO_ONLINE_QIDS := Q351865 Q88 Q430328 Q1025995
DEMO_ONLINE_PINNED_PAGE := sn83026170/1820-03-20
# A soft expectation, not a pin: LOC re-indexes, so the count moves (38 when this
# was written, 43 a week later). The verifier warns on a difference and fails only
# if the pinned page the demo's narrative rests on has disappeared.
DEMO_ONLINE_EXPECTED_MENTIONS := 38

help:  ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "%-20s %s\n", $$1, $$2}'

demo: fetch-demo-data  ## Run the full demo pipeline offline and deterministically
	@mkdir -p demo
	@echo "Initialising database..."
	@uv run genealogy init --database $(DEMO_DB) > /dev/null
	@echo "Ingesting GEDCOM..."
	@uv run genealogy ingest --gedcom $(DEMO_GED) --source-id waugh-ged --database $(DEMO_DB) > /dev/null
	@PERSON_ID=$$(uv run python -c "import duckdb; conn = duckdb.connect('$(DEMO_DB)'); print(conn.execute('$(DEMO_SUBJECT_QUERY)').fetchone()[0]); conn.close()"); \
	echo "Rendering report for person $$PERSON_ID (most assertions)..."; \
	uv run genealogy report $$PERSON_ID --database $(DEMO_DB) --out demo/report.md > /dev/null; \
	uv run genealogy report $$PERSON_ID --format html --database $(DEMO_DB) --out demo/report.html > /dev/null
	@echo ""
	@echo "Demo complete. Outputs:"
	@echo "  $(CURDIR)/demo/report.md"
	@echo "  $(CURDIR)/demo/report.html"
	@echo ""
	@echo "Every line carries the source and record pointer it came from."

demo-online: demo fetch-demo-data  ## Run the demo plus networked cross-dataset beats, in its own database (needs network)
	@mkdir -p demo
	@echo "Initialising the online database (separate from the offline one)..."
	@uv run genealogy init --database $(DEMO_ONLINE_DB) > /dev/null
	@uv run genealogy ingest --gedcom $(DEMO_GED) --source-id waugh-ged --database $(DEMO_ONLINE_DB) > /dev/null
	@PERSON_ID=$$(uv run python -c "import duckdb; conn = duckdb.connect('$(DEMO_ONLINE_DB)'); print(conn.execute('$(DEMO_SUBJECT_QUERY)').fetchone()[0]); conn.close()"); \
	echo ""; \
	echo "=== Chronicling America beat ==="; \
	echo "Searching for newspaper mentions of $$PERSON_ID..."; \
	uv run genealogy chronicling $$PERSON_ID --database $(DEMO_ONLINE_DB); \
	echo ""; \
	echo "=== Wikidata beat ==="; \
	echo "Fetching Wikidata entities for place QIDs: $(DEMO_ONLINE_QIDS)"; \
	uv run genealogy wikidata $(DEMO_ONLINE_QIDS) --database $(DEMO_ONLINE_DB); \
	echo ""; \
	echo "Rendering online report for $$PERSON_ID..."; \
	uv run genealogy report $$PERSON_ID --database $(DEMO_ONLINE_DB) --out demo/report-online.md > /dev/null; \
	uv run genealogy report $$PERSON_ID --format html --database $(DEMO_ONLINE_DB) --out demo/report-online.html > /dev/null; \
	echo ""; \
	echo "=== Verification ==="; \
	uv run python scripts/verify_demo_online.py demo/report-online.md $(DEMO_ONLINE_EXPECTED_MENTIONS); \
	echo ""; \
	echo "Demo-online complete. Outputs:"; \
	echo "  $(CURDIR)/demo/report-online.md"; \
	echo "  $(CURDIR)/demo/report-online.html"; \
	echo ""; \
	echo "The online report adds newspaper mentions with clickable LOC URLs and"; \
	echo "the cross-dataset evidence the offline demo deliberately does not show."; \
	echo "The Wikidata beat ingested the four place QIDs as place rows with"; \
	echo "coordinates and parent-place links."

fetch-demo-data:  ## Fetch the demo GEDCOM dataset and verify its checksum
	@mkdir -p .cache/demo
	@if [ ! -f $(DEMO_GED) ]; then \
		echo "Fetching demo dataset from $(DEMO_URL)..."; \
		curl -sSL -o $(DEMO_GED) $(DEMO_URL); \
	fi
	@uv run python scripts/verify_demo_data.py $(DEMO_GED) $(DEMO_SHA256)

GEONAMES_CACHE := .cache/geonames
GEONAMES_US_ZIP := $(GEONAMES_CACHE)/US.zip
GEONAMES_ADMIN1 := $(GEONAMES_CACHE)/admin1CodesASCII.txt
GEONAMES_ADMIN2 := $(GEONAMES_CACHE)/admin2Codes.txt
GEONAMES_DUMP_BASE := https://download.geonames.org/export/dump

fetch-geonames:  ## Fetch the GeoNames bulk dump (US) and admin code files
	@mkdir -p $(GEONAMES_CACHE)
	@if [ ! -f $(GEONAMES_US_ZIP) ]; then \
		echo "Fetching GeoNames US dump from $(GEONAMES_DUMP_BASE)/US.zip..."; \
		curl -sSL -A "origin-tree/0.1 (genealogy data layer; contact: project maintainer)" \
			-o $(GEONAMES_US_ZIP) $(GEONAMES_DUMP_BASE)/US.zip; \
	fi
	@if [ ! -f $(GEONAMES_ADMIN1) ]; then \
		echo "Fetching GeoNames admin1 codes..."; \
		curl -sSL -A "origin-tree/0.1 (genealogy data layer; contact: project maintainer)" \
			-o $(GEONAMES_ADMIN1) $(GEONAMES_DUMP_BASE)/admin1CodesASCII.txt; \
	fi
	@if [ ! -f $(GEONAMES_ADMIN2) ]; then \
		echo "Fetching GeoNames admin2 codes..."; \
		curl -sSL -A "origin-tree/0.1 (genealogy data layer; contact: project maintainer)" \
			-o $(GEONAMES_ADMIN2) $(GEONAMES_DUMP_BASE)/admin2Codes.txt; \
	fi
	@echo "GeoNames cache ready at $(GEONAMES_CACHE)"

test:  ## Run the test suite
	uv run pytest -q

export: demo  ## Export the derived dataset as a Frictionless Data Package
	@rm -rf demo/package
	@uv run genealogy export demo/package --database $(DEMO_DB)
	@echo ""
	@echo "Package written to demo/package/ (CSVs + datapackage.json + README.md)."
	@echo "Reload with: uv run genealogy import-package demo/package --database <fresh.duckdb>"

check:  ## Run every quality gate (fast checks, ruff, pytest, demo, audit)
	uv run python -m scripts.checks --full

clean:  ## Remove generated demo output and data cache
	rm -rf .cache *.duckdb
