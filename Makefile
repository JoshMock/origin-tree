.PHONY: demo test check fetch-demo-data clean help

DEMO_DB := .cache/demo/demo.duckdb
DEMO_GED := .cache/demo/waugh.ged
DEMO_URL := https://raw.githubusercontent.com/R-Computing-Lab/tidygedcom/refs/heads/main/inst/extdata/waugh.ged
DEMO_SHA256 := 70f0cbd8b3dacf29fe528671e1772dd06f82d890fc9bba9f0935cdcce69fa8ba

help:  ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "%-20s %s\n", $$1, $$2}'

demo: fetch-demo-data  ## Run the full demo pipeline offline and deterministically
	@mkdir -p demo
	@echo "Initialising database..."
	@uv run genealogy init --database $(DEMO_DB) > /dev/null
	@echo "Ingesting GEDCOM..."
	@uv run genealogy ingest --gedcom $(DEMO_GED) --source-id waugh-ged --database $(DEMO_DB) > /dev/null
	@PERSON_ID=$$(uv run python -c "import duckdb; conn = duckdb.connect('$(DEMO_DB)'); print(conn.execute('SELECT subject_id FROM assertion GROUP BY subject_id ORDER BY count(*) DESC, subject_id LIMIT 1').fetchone()[0]); conn.close()"); \
	echo "Rendering report for person $$PERSON_ID (most assertions)..."; \
	uv run genealogy report $$PERSON_ID --database $(DEMO_DB) --out demo/report.md > /dev/null; \
	uv run genealogy report $$PERSON_ID --format html --database $(DEMO_DB) --out demo/report.html > /dev/null
	@echo ""
	@echo "Demo complete. Outputs:"
	@echo "  $(CURDIR)/demo/report.md"
	@echo "  $(CURDIR)/demo/report.html"
	@echo ""
	@echo "Every line carries the source and record pointer it came from."

fetch-demo-data:  ## Fetch the demo GEDCOM dataset and verify its checksum
	@mkdir -p .cache/demo
	@if [ ! -f $(DEMO_GED) ]; then \
		echo "Fetching demo dataset from $(DEMO_URL)..."; \
		curl -sSL -o $(DEMO_GED) $(DEMO_URL); \
	fi
	@uv run python scripts/verify_demo_data.py $(DEMO_GED) $(DEMO_SHA256)

test:  ## Run the test suite
	uv run pytest -q

check:  ## Run all checks including tests and guardrails
	uv run pytest -q
	uv run python scripts/checks.py --full

clean:  ## Remove generated demo output and data cache
	rm -rf .cache *.duckdb
