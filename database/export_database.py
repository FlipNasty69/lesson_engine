from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATABASE_PATH = PROJECT_ROOT / "database" / "lesson_dashboard.sqlite3"


def export_database(
    database_path: str | Path = DEFAULT_DATABASE_PATH,
    output_path: str | Path = PROJECT_ROOT / "bigdata_preview.xlsx",
) -> Path:
    source = Path(database_path)
    destination = Path(output_path)
    if not source.is_file():
        raise FileNotFoundError(f"Database file not found: {source}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(source) as connection:
        table_names = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        with pd.ExcelWriter(destination, engine="openpyxl") as writer:
            for table_name in table_names:
                escaped_name = table_name.replace('"', '""')
                frame = pd.read_sql_query(
                    f'SELECT * FROM "{escaped_name}"', connection
                )
                frame.to_excel(
                    writer,
                    sheet_name=table_name[:31],
                    index=False,
                )
    return destination


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Export every SQLite table and row to an Excel workbook."
    )
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE_PATH)
    parser.add_argument(
        "--output",
        type=Path,
        default=PROJECT_ROOT / "bigdata_preview.xlsx",
    )
    args = parser.parse_args()
    destination = export_database(args.database, args.output)
    print(f"Exported all database tables to {destination}")


if __name__ == "__main__":
    main()
