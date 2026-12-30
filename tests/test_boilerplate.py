"""样板自检：确认凭证边界和表结构没有漏配。"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_env_is_gitignored():
    lines = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".env" in lines


def test_env_example_lists_required_keys():
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    for key in ("GITHUB_READ_PAT", "GITHUB_WRITE_PAT", "SANDBOX_REPO", "DATABASE_URL"):
        assert key in text


def test_audit_table_has_unique_action_id():
    sql = (ROOT / "db" / "init.sql").read_text(encoding="utf-8")
    assert "action_id" in sql and "PRIMARY KEY" in sql


def test_compose_defines_postgres():
    text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "postgres:16" in text and "5432:5432" in text
