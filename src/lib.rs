//! Origin Tree: a genealogy data layer where every claim carries its source.
//!
//! The canonical schema is authored here as Rust types (decision 2026-10-25).
//! SQL DDL for DuckDB is generated from these types in task 1.2, and the same
//! types are the interchange shape for JSON Schema later.

pub mod models;
pub mod schema;
