"""scripts/backup_db.py — 값 이스케이프와 (MySQL 이 있을 때) 실제 백업·확인."""

import datetime as dt
import importlib.util
import os
import pathlib
import subprocess
import sys
from decimal import Decimal

import pytest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "backup_db.py"
spec = importlib.util.spec_from_file_location("backup_db", SCRIPT)
backup_db = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backup_db)


def test_literal_escapes_values_onto_one_line():
    assert backup_db.literal(None) == "NULL"
    assert backup_db.literal(True) == "1" and backup_db.literal(False) == "0"
    assert backup_db.literal(7) == "7" and backup_db.literal(Decimal("1.50")) == "1.50"
    assert backup_db.literal(dt.datetime(2026, 12, 16, 9, 30, 0, 5)) == "'2026-12-16 09:30:00.000005'"
    assert backup_db.literal(dt.date(2026, 12, 16)) == "'2026-12-16'"
    assert backup_db.literal(dt.time(13, 0)) == "'13:00:00'"
    assert backup_db.literal(b"\x00\xff") == "X'00ff'"
    raw = "it's \"q\"\nnew;line\\b\r\0\x1a 한글 😀"
    out = backup_db.literal(raw)
    assert "\n" not in out and "\r" not in out
    assert out == "'it\\'s \"q\"\\nnew;line\\\\b\\r\\0\\Z 한글 😀'"


def test_refuses_non_mysql(tmp_path):
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{tmp_path / 'x.db'}"}
    res = subprocess.run([sys.executable, str(SCRIPT), "--out", str(tmp_path / "b.sql")],
                         env=env, capture_output=True, text=True, check=False)
    assert res.returncode == 1 and "MySQL" in res.stdout and not (tmp_path / "b.sql").exists()


@pytest.mark.skipif(not os.getenv("TEST_DATABASE_URL"), reason="MySQL(TEST_DATABASE_URL) 이 있을 때만")
def test_backup_mysql(tmp_path, people):
    out = tmp_path / "b.sql"
    env = {**os.environ, "DATABASE_URL": os.environ["TEST_DATABASE_URL"]}
    res = subprocess.run([sys.executable, str(SCRIPT), "--out", str(out)],
                         env=env, capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "확인 완료" in res.stdout and "***" in res.stdout  # 비밀번호는 가린다
    sql = out.read_text(encoding="utf-8")
    assert "CREATE TABLE `users`" in sql and "INSERT INTO `users`" in sql
