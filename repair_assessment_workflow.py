from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path(".env"))

from sqlalchemy import text
from database import engine

with engine.begin() as conn:
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS assessment_evidence_files (
            id SERIAL PRIMARY KEY,
            assessment_id INTEGER NOT NULL
                REFERENCES assessments(id) ON DELETE CASCADE,
            file_name VARCHAR(500) NOT NULL,
            content_type VARCHAR(200),
            file_size INTEGER NOT NULL,
            sha256 VARCHAR(64) NOT NULL,
            stage VARCHAR(50) NOT NULL DEFAULT 'evidence_upload',
            content BYTEA NOT NULL,
            uploaded_by INTEGER
                REFERENCES users(id) ON DELETE SET NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            CONSTRAINT uq_assessment_evidence_hash
                UNIQUE (assessment_id, sha256)
        )
    """))

    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS
        ix_assessment_evidence_files_assessment_id
        ON assessment_evidence_files(assessment_id)
    """))

    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS assessment_workflows (
            id SERIAL PRIMARY KEY,
            assessment_id INTEGER NOT NULL UNIQUE
                REFERENCES assessments(id) ON DELETE CASCADE,
            scope_version INTEGER NOT NULL DEFAULT 1,
            controls JSON NOT NULL DEFAULT '[]',
            control_changes JSON NOT NULL DEFAULT '[]',
            evidence_records JSON NOT NULL DEFAULT '[]',
            evaluation_runs JSON NOT NULL DEFAULT '[]',
            improvement_plans JSON NOT NULL DEFAULT '[]',
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """))

    for table in ("assessment_workflows", "assessment_evidence_files"):
        result = conn.execute(
            text("SELECT to_regclass(:name)"),
            {"name": "public." + table}
        ).scalar()
        print(table, "OK" if result else "MISSING")

print("Repair script finished.")
