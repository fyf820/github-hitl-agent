"""验证 Postgres 连接、checkpoint 表与审计表是否就绪。"""

import psycopg
import pytest
from langgraph.checkpoint.postgres import PostgresSaver

from src.config import get_config

DATABASE_URL = get_config()["DATABASE_URL"]

pytestmark = pytest.mark.skipif(not DATABASE_URL, reason="DATABASE_URL not set in .env")


def test_postgres_saver_setup_and_tables():
    try:
        with PostgresSaver.from_conn_string(DATABASE_URL) as saver:
            saver.setup()
        with psycopg.connect(DATABASE_URL) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1"
                )
                tables = [row[0] for row in cur.fetchall()]
    except psycopg.OperationalError as exc:
        pytest.skip(f"Postgres not running: {type(exc).__name__}")

    assert "audit_log" in tables
    assert any(t.startswith("checkpoints") for t in tables), tables
