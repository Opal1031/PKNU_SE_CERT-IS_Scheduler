"""운영 DB 전체를 SQL 파일 하나로 내려받는다(백업).

Aiven 무료 MySQL은 자동 백업이 없고 2026-12-21에 데이터와 함께 삭제된다. mysqldump 가 없어도
백엔드를 실행하는 Python 환경만으로 돌도록 만들었다. 읽기만 하고 DB는 바꾸지 않는다.

    cd backend
    python scripts/backup_db.py                 # backups/certis-날짜-시각.sql 로 저장
    python scripts/backup_db.py --out my.sql    # 저장 위치 지정

파일에는 테이블 구조(CREATE TABLE)와 모든 행(INSERT)이 들어간다. 다 쓴 뒤 파일을 다시 읽어
테이블마다 행 수가 DB와 같은지 확인한다. 복원은 mysql 클라이언트로 한다(backend/README.md 참고).

⚠️ 백업 파일에는 비밀번호 해시와 회원 정보가 들어 있다. backups/ 는 git 에서 제외되어 있으니
다른 곳에 올리지 말 것.

DB 주소는 환경 변수 DATABASE_URL(+ DATABASE_SSL_CA), 없으면 backend/.env 를 쓴다. 비밀 값은 출력하지 않는다.
"""

import argparse
import datetime as dt
import os
import pathlib
import re
import sys
from decimal import Decimal

BACKEND = pathlib.Path(__file__).resolve().parents[1]
BATCH = 200  # INSERT 한 문장에 담는 행 수


def load_env() -> None:
    """backend/.env 를 환경 변수로 올린다. 이미 설정된 값은 덮어쓰지 않는다(app 을 불러오기 전에 해야 함)."""
    path = BACKEND / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def literal(value: object) -> str:
    """파이썬 값을 MySQL SQL 리터럴로. 문자열의 줄바꿈도 이스케이프해 한 문장이 한 줄에 들어가게 한다."""
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int | float | Decimal):
        return str(value)
    if isinstance(value, dt.datetime | dt.date | dt.time):
        return "'" + value.isoformat(sep=" ") + "'" if isinstance(value, dt.datetime) else f"'{value.isoformat()}'"
    if isinstance(value, bytes | bytearray | memoryview):
        return "X'" + bytes(value).hex() + "'"
    text = str(value)
    for old, new in (("\\", "\\\\"), ("'", "\\'"), ("\n", "\\n"), ("\r", "\\r"), ("\0", "\\0"), ("\x1a", "\\Z")):
        text = text.replace(old, new)
    return f"'{text}'"


def main() -> int:
    parser = argparse.ArgumentParser(description="DB 전체를 SQL 파일로 백업한다(읽기 전용).")
    parser.add_argument("--out", type=pathlib.Path, help="저장할 파일(기본: backend/backups/certis-날짜-시각.sql)")
    args = parser.parse_args()

    load_env()
    sys.path.insert(0, str(BACKEND))
    from sqlalchemy import inspect, text

    import app.models  # noqa: F401  (모든 테이블을 Base.metadata 에 등록)
    from app.db.base import Base
    from app.db.session import engine

    print(f"DB: {engine.url.render_as_string(hide_password=True)}")
    if engine.dialect.name != "mysql":
        print("MySQL(운영 DB) 주소가 아님 — DATABASE_URL 을 확인할 것")
        return 1

    out = args.out or BACKEND / "backups" / f"certis-{dt.datetime.now():%Y%m%d-%H%M}.sql"
    out.parent.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    with engine.connect() as conn, out.open("w", encoding="utf-8") as f:
        existing = set(inspect(conn).get_table_names())
        # 외래 키 순서(부모 먼저). 모델에 없는 테이블도 빠뜨리지 않고 뒤에 붙인다.
        ordered = [t.name for t in Base.metadata.sorted_tables if t.name in existing]
        ordered += sorted(existing - set(ordered))
        f.write(f"-- CERT-IS DB 백업 {dt.datetime.now():%Y-%m-%d %H:%M:%S}\n")
        f.write("SET NAMES utf8mb4;\nSET FOREIGN_KEY_CHECKS=0;\n\n")
        for name in ordered:
            create = conn.execute(text(f"SHOW CREATE TABLE `{name}`")).one()[1]
            f.write(f"DROP TABLE IF EXISTS `{name}`;\n{create};\n")
            result = conn.execute(text(f"SELECT * FROM `{name}`"))
            columns = ", ".join(f"`{c}`" for c in result.keys())
            rows = 0
            while batch := result.fetchmany(BATCH):
                values = ",\n".join("(" + ", ".join(literal(v) for v in row) + ")" for row in batch)
                f.write(f"INSERT INTO `{name}` ({columns}) VALUES\n{values};\n")
                rows += len(batch)
            counts[name] = rows
            f.write("\n")
        f.write("SET FOREIGN_KEY_CHECKS=1;\n")

    # 확인: 파일을 다시 읽어 테이블마다 INSERT 된 행 수가 DB에서 읽은 수와 같은지 본다.
    written: dict[str, int] = dict.fromkeys(counts, 0)
    table = None
    for line in out.read_text(encoding="utf-8").splitlines():
        if m := re.match(r"INSERT INTO `([^`]+)`", line):
            table = m[1]
        elif table and line.startswith("("):
            written[table] += 1
            if line.endswith(";"):
                table = None
    print(f"\n{'테이블':<24}{'행':>8}")
    for name, rows in counts.items():
        print(f"{name:<24}{rows:>8}{'' if written[name] == rows else '  ← 파일과 다름!'}")
    ok = written == counts
    size = out.stat().st_size
    result = "확인 완료" if ok else "확인 실패"
    print(f"\n{result}: 테이블 {len(counts)}개, 행 {sum(counts.values())}개, {size / 1024:.1f}KB")
    print(f"저장 위치: {out}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
