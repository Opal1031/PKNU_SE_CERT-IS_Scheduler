"""scripts/cleanup_workspaces.py (#34) — 기본은 확인만, 표시된 활동만 지우는지 확인한다.

스크립트는 실행할 때 DATABASE_URL 로 엔진을 만들기 때문에 별도 프로세스로 돌린다.
CI 의 MySQL 과 상관없이 임시 SQLite 파일을 쓴다.
"""

import os
import pathlib
import subprocess
import sys

from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session

import app.models  # noqa: F401  모든 테이블 등록
from app.db.base import Base
from app.models import ChatRoom, Message, User, Workspace, WorkspaceMember

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "cleanup_workspaces.py"


def _seed(url: str) -> dict[str, int]:
    engine = create_engine(url)

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_conn, _record):
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    with Session(engine) as db:
        user = User(username="u", name="u", role="member", password_hash="x")
        db.add(user)
        db.flush()
        ids = {}
        for name in ("남길 활동", "점검-삭제예정"):
            ws = Workspace(type="study", name=name, initial="QA", field="암호학", leader_id=user.id, created_by=user.id)
            ws.memberships = [WorkspaceMember(user_id=user.id)]
            db.add(ws)
            db.flush()
            room = ChatRoom(workspace_id=ws.id, name="방", created_by=user.id)
            db.add(room)
            db.flush()
            db.add(Message(room_id=room.id, author_id=user.id, body="hi"))
            ids[name] = ws.id
        db.commit()
    engine.dispose()
    return ids


def _run(url: str, *args: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "DATABASE_URL": url, "APP_ENV": "local"}
    return subprocess.run([sys.executable, str(SCRIPT), *args], env=env, capture_output=True, text=True, timeout=60)


def _names(url: str) -> list[str]:
    engine = create_engine(url)
    with Session(engine) as db:
        names = list(db.scalars(select(Workspace.name).order_by(Workspace.id)))
    engine.dispose()
    return names


def test_dry_run_then_apply_removes_only_marked_workspace(tmp_path):
    url = f"sqlite:///{tmp_path / 'cleanup.db'}"
    ids = _seed(url)
    keep, drop = str(ids["남길 활동"]), str(ids["점검-삭제예정"])

    dry = _run(url, "--id", drop)
    assert dry.returncode == 0, dry.stderr
    assert "dry-run" in dry.stdout
    assert _names(url) == ["남길 활동", "점검-삭제예정"]

    # 표시('-삭제예정')가 없는 활동은 --any-name 없이는 거부하고 아무것도 지우지 않는다.
    refused = _run(url, "--id", keep, "--id", drop, "--apply")
    assert refused.returncode == 1
    assert _names(url) == ["남길 활동", "점검-삭제예정"]

    applied = _run(url, "--id", drop, "--apply")
    assert applied.returncode == 0, applied.stderr
    assert _names(url) == ["남길 활동"]
    engine = create_engine(url)
    with Session(engine) as db:
        assert db.scalar(select(ChatRoom.workspace_id)) == int(keep)
        assert len(list(db.scalars(select(Message.id)))) == 1
    engine.dispose()


def test_unknown_id_deletes_nothing(tmp_path):
    url = f"sqlite:///{tmp_path / 'cleanup.db'}"
    ids = _seed(url)
    res = _run(url, "--id", str(ids["점검-삭제예정"]), "--id", "999", "--apply")
    assert res.returncode == 1 and "999" in res.stdout
    assert len(_names(url)) == 2
