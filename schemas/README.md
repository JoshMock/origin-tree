# Schemas

Schema documentation and per-source field mappings.

The canonical schema itself is authored as Rust types in `src/models.rs` and
emitted as SQL by `ort schema`. Per-source mappings live here so that adding a
source never means changing the core model.