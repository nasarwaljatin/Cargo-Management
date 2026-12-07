"""Write the relational schema as SQL DDL for PostgreSQL and MySQL.

    python -m cargo.ddl            # regenerates sql/schema.postgresql.sql and sql/schema.mysql.sql
"""
from __future__ import annotations

from pathlib import Path

from sqlalchemy.dialects import mysql, postgresql
from sqlalchemy.schema import CreateIndex, CreateTable

from . import models  # noqa: F401  (registers the tables)
from .db import Base

SQL_DIR = Path(__file__).resolve().parent.parent / "sql"
DIALECTS = {"postgresql": postgresql.dialect(), "mysql": mysql.dialect()}


def ddl(dialect_name: str) -> str:
    dialect = DIALECTS[dialect_name]
    parts = [f"-- Cargo Logistics & Freight Management: {dialect_name} schema.",
             "-- Generated from cargo/models.py by `python -m cargo.ddl`; do not edit by hand.", ""]
    for table in Base.metadata.sorted_tables:
        parts.append(str(CreateTable(table).compile(dialect=dialect)).strip() + ";\n")
        for index in sorted(table.indexes, key=lambda i: i.name or ""):
            parts.append(str(CreateIndex(index).compile(dialect=dialect)).strip() + ";\n")
    text = "\n".join(parts)
    return "\n".join(line.rstrip() for line in text.splitlines()) + "\n"


def main() -> None:
    for name in DIALECTS:
        path = SQL_DIR / f"schema.{name}.sql"
        path.write_text(ddl(name), encoding="utf-8", newline="\n")
        print(f"wrote {path.relative_to(SQL_DIR.parent)}")


if __name__ == "__main__":
    main()
