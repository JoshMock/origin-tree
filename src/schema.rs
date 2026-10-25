//! Canonical schema v0 as SQL DDL.
//!
//! The table definitions live here, next to the Rust structs they mirror, and
//! `ort schema` emits the `CREATE TABLE` statements for DuckDB. A test asserts
//! each table's column list matches the serialised field names of its struct,
//! so adding a field to one without the other fails the test run instead of
//! drifting silently.
//!
//! Nullability is derived from the Rust type, not chosen here: a `String` field
//! becomes `NOT NULL`, an `Option<String>` becomes nullable. No primary keys or
//! indexes are invented at v0 — those are schema decisions, not mechanical ones.

/// One column in a canonical table.
pub struct Column {
    pub name: &'static str,
    /// DuckDB SQL type.
    pub sql_type: &'static str,
    pub nullable: bool,
}

/// One canonical table.
pub struct Table {
    pub name: &'static str,
    pub columns: &'static [Column],
}

/// The seven canonical tables, in dependency-free order.
pub const TABLES: &[Table] = &[
    Table {
        name: "person",
        columns: &[
            Column {
                name: "person_id",
                sql_type: "TEXT",
                nullable: false,
            },
            Column {
                name: "canonical_name",
                sql_type: "TEXT",
                nullable: false,
            },
            Column {
                name: "sex",
                sql_type: "TEXT",
                nullable: true,
            },
            Column {
                name: "birth_date",
                sql_type: "TEXT",
                nullable: true,
            },
            Column {
                name: "death_date",
                sql_type: "TEXT",
                nullable: true,
            },
        ],
    },
    Table {
        name: "person_name",
        columns: &[
            Column {
                name: "person_id",
                sql_type: "TEXT",
                nullable: false,
            },
            Column {
                name: "name",
                sql_type: "TEXT",
                nullable: false,
            },
            Column {
                name: "given",
                sql_type: "TEXT",
                nullable: true,
            },
            Column {
                name: "surname",
                sql_type: "TEXT",
                nullable: true,
            },
            Column {
                name: "prefix",
                sql_type: "TEXT",
                nullable: true,
            },
            Column {
                name: "suffix",
                sql_type: "TEXT",
                nullable: true,
            },
            Column {
                name: "valid_from",
                sql_type: "TEXT",
                nullable: true,
            },
            Column {
                name: "valid_to",
                sql_type: "TEXT",
                nullable: true,
            },
            Column {
                name: "source_id",
                sql_type: "TEXT",
                nullable: false,
            },
        ],
    },
    Table {
        name: "place",
        columns: &[
            Column {
                name: "place_id",
                sql_type: "TEXT",
                nullable: false,
            },
            Column {
                name: "name",
                sql_type: "TEXT",
                nullable: false,
            },
            Column {
                name: "latitude",
                sql_type: "DOUBLE",
                nullable: true,
            },
            Column {
                name: "longitude",
                sql_type: "DOUBLE",
                nullable: true,
            },
            Column {
                name: "parent_place_id",
                sql_type: "TEXT",
                nullable: true,
            },
            Column {
                name: "valid_from",
                sql_type: "TEXT",
                nullable: true,
            },
            Column {
                name: "valid_to",
                sql_type: "TEXT",
                nullable: true,
            },
        ],
    },
    Table {
        name: "event",
        columns: &[
            Column {
                name: "event_id",
                sql_type: "TEXT",
                nullable: false,
            },
            Column {
                name: "type",
                sql_type: "TEXT",
                nullable: false,
            },
            Column {
                name: "date_start",
                sql_type: "TEXT",
                nullable: true,
            },
            Column {
                name: "date_end",
                sql_type: "TEXT",
                nullable: true,
            },
            Column {
                name: "place_id",
                sql_type: "TEXT",
                nullable: true,
            },
        ],
    },
    Table {
        name: "participation",
        columns: &[
            Column {
                name: "event_id",
                sql_type: "TEXT",
                nullable: false,
            },
            Column {
                name: "person_id",
                sql_type: "TEXT",
                nullable: false,
            },
            Column {
                name: "role",
                sql_type: "TEXT",
                nullable: false,
            },
        ],
    },
    Table {
        name: "relationship",
        columns: &[
            Column {
                name: "subject_id",
                sql_type: "TEXT",
                nullable: false,
            },
            Column {
                name: "predicate",
                sql_type: "TEXT",
                nullable: false,
            },
            Column {
                name: "object_id",
                sql_type: "TEXT",
                nullable: false,
            },
            Column {
                name: "valid_from",
                sql_type: "TEXT",
                nullable: true,
            },
            Column {
                name: "valid_to",
                sql_type: "TEXT",
                nullable: true,
            },
            Column {
                name: "source_id",
                sql_type: "TEXT",
                nullable: false,
            },
        ],
    },
    Table {
        name: "assertion",
        columns: &[
            Column {
                name: "assertion_id",
                sql_type: "TEXT",
                nullable: false,
            },
            Column {
                name: "subject_id",
                sql_type: "TEXT",
                nullable: false,
            },
            Column {
                name: "predicate",
                sql_type: "TEXT",
                nullable: false,
            },
            Column {
                name: "object_id",
                sql_type: "TEXT",
                nullable: false,
            },
            Column {
                name: "source_id",
                sql_type: "TEXT",
                nullable: false,
            },
            Column {
                name: "source_record_id",
                sql_type: "TEXT",
                nullable: true,
            },
            Column {
                name: "confidence",
                sql_type: "TEXT",
                nullable: false,
            },
            Column {
                name: "method",
                sql_type: "TEXT",
                nullable: false,
            },
            Column {
                name: "created_at",
                sql_type: "TEXT",
                nullable: false,
            },
        ],
    },
];

/// Emit the whole schema as SQL, idempotent so `ort init` can run it twice.
pub fn ddl() -> String {
    let mut out = String::new();
    for table in TABLES {
        out.push_str(&format!("CREATE TABLE IF NOT EXISTS {} (\n", table.name));
        let last = table.columns.len().saturating_sub(1);
        for (index, column) in table.columns.iter().enumerate() {
            let not_null = if column.nullable { "" } else { " NOT NULL" };
            out.push_str(&format!(
                "    {} {}{}",
                column.name, column.sql_type, not_null
            ));
            if index != last {
                out.push(',');
            }
            out.push('\n');
        }
        out.push_str(");\n\n");
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::models::{Assertion, Event, Participation, Person, PersonName, Place, Relationship};
    use serde::Serialize;
    use serde_json::Value;

    /// Field names as serde sees them, i.e. the names that would be written to
    /// a Parquet or JSON interchange file.
    fn field_names<T: Serialize>(value: &T) -> Vec<String> {
        match serde_json::to_value(value).expect("serialise") {
            Value::Object(map) => map.keys().cloned().collect(),
            other => panic!("expected an object, got {other:?}"),
        }
    }

    /// The drift guard: every struct field has a column, and no column is
    /// missing from its struct.
    #[test]
    fn structs_and_tables_agree() {
        let cases: Vec<(&str, Vec<String>)> = vec![
            ("person", field_names(&Person::default())),
            ("person_name", field_names(&PersonName::default())),
            ("place", field_names(&Place::default())),
            ("event", field_names(&Event::default())),
            ("participation", field_names(&Participation::default())),
            ("relationship", field_names(&Relationship::default())),
            ("assertion", field_names(&Assertion::default())),
        ];

        assert_eq!(cases.len(), TABLES.len(), "a struct has no table");

        for (table_name, fields) in cases {
            let table = TABLES
                .iter()
                .find(|table| table.name == table_name)
                .unwrap_or_else(|| panic!("no table named {table_name}"));
            let columns: Vec<String> = table.columns.iter().map(|c| c.name.to_string()).collect();
            let mut missing_in_table: Vec<&String> =
                fields.iter().filter(|f| !columns.contains(f)).collect();
            let mut missing_in_struct: Vec<&String> =
                columns.iter().filter(|c| !fields.contains(c)).collect();
            missing_in_table.sort();
            missing_in_struct.sort();
            assert!(
                missing_in_table.is_empty() && missing_in_struct.is_empty(),
                "{table_name}: fields without columns {missing_in_table:?}, columns without fields {missing_in_struct:?}"
            );
        }
    }

    #[test]
    fn ddl_is_idempotent_and_names_every_table() {
        let sql = ddl();
        for table in TABLES {
            assert!(
                sql.contains(&format!("CREATE TABLE IF NOT EXISTS {} (", table.name)),
                "{} missing from DDL",
                table.name
            );
        }
        // Runs twice without error against a real DuckDB.
        let conn = duckdb::Connection::open_in_memory().expect("in-memory DuckDB");
        conn.execute_batch(&sql).expect("first apply");
        conn.execute_batch(&sql).expect("second apply");
        let count: i64 = conn
            .query_row(
                "SELECT count(*) FROM duckdb_tables() WHERE table_name NOT LIKE 'duckdb_%'",
                [],
                |row| row.get(0),
            )
            .expect("counting tables");
        assert_eq!(count as usize, TABLES.len());
    }
}
