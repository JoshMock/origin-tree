# Schemas

Schema documentation and per-source field mappings.

The canonical schema itself is authored as Pydantic models in
`src/genealogy/models.py` and emitted as SQL by `genealogy schema`. Per-source
mappings live here so that adding a source never means changing the core model.