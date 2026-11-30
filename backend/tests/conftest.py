"""테스트 공통 fixture. 테스트마다 테이블을 새로 만들어 서로 영향을 주지 않는다."""

import datetime as dt
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.routes import reservations
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import User
from tests.support import TestingSession, engine, make_user, override_get_db

# 예약 테스트는 '2026-12-01' 같은 고정 날짜를 쓴다. 실제 날짜가 지나도 깨지지 않도록
# 예약 기준 시각을 2026-11-20 09:00(한국 시각)으로 고정한다. 바꾸려면 테스트에서 다시 덮어쓴다.
FROZEN_NOW = dt.datetime(2026, 11, 20, 9, 0, tzinfo=reservations.KST)


@pytest.fixture(autouse=True)
def frozen_now(monkeypatch: pytest.MonkeyPatch) -> dt.datetime:
    monkeypatch.setattr(reservations, "seoul_now", lambda: FROZEN_NOW)
    return FROZEN_NOW


@pytest.fixture()
def db() -> Iterator[Session]:
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    session = TestingSession()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def client(db: Session) -> Iterator[TestClient]:
    """앱의 DB 의존성(get_db)을 테스트 DB 세션으로 바꾼 클라이언트."""
    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture()
def people(db: Session) -> dict[str, User]:
    """임원진 1명, 일반부원 3명."""
    return {
        "officer": make_user(db, "officer", role="officer"),
        "alice": make_user(db, "alice"),
        "bob": make_user(db, "bob"),
        "carol": make_user(db, "carol"),
    }
