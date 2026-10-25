//! `ort` — the Origin Tree command line.
//!
//! Phase 1 walking skeleton: the two commands the plan promises (`init` and
//! `serve`), plus a probe so a fresh clone can prove the DuckDB dependency
//! works before any ingestion code exists.

use anyhow::{Context, Result};
use clap::{Parser, Subcommand};
use std::path::PathBuf;

/// Origin Tree: a genealogy data layer where every claim carries its source.
#[derive(Debug, Parser)]
#[command(name = "ort", version, about, long_about = None)]
struct Cli {
    #[command(subcommand)]
    command: Command,
}

#[derive(Debug, Subcommand)]
enum Command {
    /// Create the local database and load the canonical schema.
    Init {
        /// Where to put the database file.
        #[arg(long, default_value = "ort.duckdb")]
        database: PathBuf,
    },
    /// Print the canonical schema as SQL DDL.
    Schema,
    /// Answer questions from the local database.
    Serve {
        /// Database file to open.
        #[arg(long, default_value = "ort.duckdb")]
        database: PathBuf,
    },
    /// Print the DuckDB version this build links against.
    Probe,
}

fn main() -> Result<()> {
    let cli = Cli::parse();

    match cli.command {
        Command::Init { database } => init(&database),
        Command::Schema => schema(),
        Command::Serve { database } => serve(&database),
        Command::Probe => probe(),
    }
}

/// Print the canonical schema. Pipe it into anything that speaks SQL.
fn schema() -> Result<()> {
    print!("{}", ort::schema::ddl());
    Ok(())
}

/// Create the database and apply the canonical schema.
fn init(database: &PathBuf) -> Result<()> {
    let conn = duckdb::Connection::open(database)
        .with_context(|| format!("opening database at {}", database.display()))?;
    let version: String = conn
        .query_row("SELECT version()", [], |row| row.get(0))
        .context("asking DuckDB for its version")?;
    conn.execute_batch(&ort::schema::ddl())
        .context("applying the canonical schema")?;
    let tables: i64 = conn
        .query_row(
            "SELECT count(*) FROM duckdb_tables() WHERE table_name NOT LIKE 'duckdb_%'",
            [],
            |row| row.get(0),
        )
        .context("counting canonical tables")?;
    println!(
        "initialised {} (DuckDB {version}, {tables} canonical tables)",
        database.display()
    );
    Ok(())
}

/// Open an existing database. Queries arrive in task 1.5.
fn serve(database: &PathBuf) -> Result<()> {
    if !database.exists() {
        anyhow::bail!(
            "{} does not exist; run `ort init --database {}` first",
            database.display(),
            database.display()
        );
    }
    let _conn = duckdb::Connection::open(database)
        .with_context(|| format!("opening database at {}", database.display()))?;
    println!(
        "serving {} — the person query lands in task 1.5",
        database.display()
    );
    Ok(())
}

fn probe() -> Result<()> {
    let conn = duckdb::Connection::open_in_memory().context("opening in-memory DuckDB")?;
    let version: String = conn
        .query_row("SELECT version()", [], |row| row.get(0))
        .context("asking DuckDB for its version")?;
    println!("ort {} links DuckDB {version}", env!("CARGO_PKG_VERSION"));
    Ok(())
}
