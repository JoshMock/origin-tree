//! Canonical schema v0, authored as Rust types.
//!
//! Mirrors the seven tables in `genealogy/architecture/canonical-schema.md`.
//! Dates are strings on purpose: GEDCOM dates are fuzzy ("ABT 1820", "BET 1850
//! AND 1860"), and parsing them is its own task with its own failure modes.
//! Storing the original text now keeps the evidence intact until the parser
//! exists.
//!
//! Every table carries a `source_id`, and `Assertion` carries the record-level
//! pointer. That is the provenance claim the product rests on: a row without a
//! source is visibly unsourced rather than silently trusted.

use serde::{Deserialize, Serialize};

/// A person as a whole, independent of any single record's spelling.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct Person {
    /// Stable identifier. Content-hashed in task 1.3, not sequential.
    pub person_id: String,
    /// The name chosen for display; per-record spellings live in [`PersonName`].
    pub canonical_name: String,
    /// GEDCOM-style sex code: `M`, `F`, `U` (unknown).
    pub sex: Option<String>,
    /// Original text as recorded, e.g. `23 FEB 1886`.
    pub birth_date: Option<String>,
    /// Original text as recorded.
    pub death_date: Option<String>,
}

/// One recorded spelling of a person's name, with the window it was used.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct PersonName {
    pub person_id: String,
    pub name: String,
    pub given: Option<String>,
    pub surname: Option<String>,
    pub prefix: Option<String>,
    pub suffix: Option<String>,
    pub valid_from: Option<String>,
    pub valid_to: Option<String>,
    pub source_id: String,
}

/// A place that can change name and administrative parent over time.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct Place {
    pub place_id: String,
    pub name: String,
    pub latitude: Option<f64>,
    pub longitude: Option<f64>,
    pub parent_place_id: Option<String>,
    pub valid_from: Option<String>,
    pub valid_to: Option<String>,
}

/// Something that happened. Custom GEDCOM event types land here as `type`
/// values rather than being dropped.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct Event {
    pub event_id: String,
    /// GEDCOM tag or custom type text, e.g. `BIRT`, `MARR`, `Enslavement Article`.
    pub r#type: String,
    pub date_start: Option<String>,
    pub date_end: Option<String>,
    pub place_id: Option<String>,
}

/// A person's role in an event.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct Participation {
    pub event_id: String,
    pub person_id: String,
    /// GEDCOM role, e.g. `principal`, `witness`, `officiant`.
    pub role: String,
}

/// The working graph edge, derived from assertions.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct Relationship {
    pub subject_id: String,
    pub predicate: String,
    pub object_id: String,
    pub valid_from: Option<String>,
    pub valid_to: Option<String>,
    pub source_id: String,
}

/// An evidence-backed claim. The unit the report cites.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct Assertion {
    /// Content hash over (subject, predicate, object, source). Stable across loads.
    pub assertion_id: String,
    pub subject_id: String,
    pub predicate: String,
    pub object_id: String,
    pub source_id: String,
    /// Pointer into the source: a GEDCOM record id, a page number, an API id.
    pub source_record_id: Option<String>,
    /// `asserted`, `inferred`, `conflicting`.
    pub confidence: String,
    /// How the claim was produced, e.g. `gedcom_import`.
    pub method: String,
    pub created_at: String,
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn person_round_trips_through_json() {
        let person = Person {
            person_id: "p_001".into(),
            canonical_name: "William Waugh".into(),
            sex: Some("M".into()),
            birth_date: Some("ABT 1775".into()),
            death_date: None,
        };
        let json = serde_json::to_string(&person).expect("serialise");
        let back: Person = serde_json::from_str(&json).expect("deserialise");
        assert_eq!(back.canonical_name, "William Waugh");
        assert_eq!(back.death_date, None);
    }
}
