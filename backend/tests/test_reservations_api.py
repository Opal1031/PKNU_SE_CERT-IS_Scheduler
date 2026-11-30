"""동아리방 예약 조회·신청·변경·취소 테스트 (WBS 7.1)."""

import datetime as dt

import pytest
from sqlalchemy import select

from app.api.routes import reservations
from app.models import ReservationSlot
from tests.support import login, make_workspace

DATE = "2026-12-01"
# 09:00=540, 30분 단위
TEN, ELEVEN, TWELVE = 600, 660, 720


@pytest.fixture()
def ws(db, people):
    return make_workspace(db, "활동", people["alice"], [people["alice"], people["bob"]])


@pytest.fixture()
def other_ws(db, people):
    return make_workspace(db, "다른 활동", people["carol"], [people["carol"]])


def book(client, ws_id, head, start=TEN, end=ELEVEN, date=DATE, purpose="스터디"):
    return client.post(
        "/api/reservations",
        json={"workspaceId": ws_id, "date": date, "startMinute": start, "endMinute": end, "purpose": purpose},
        headers=head,
    )


# --- 신청 ---------------------------------------------------------------


def test_member_can_book(client, people, ws):
    res = book(client, ws.id, login(client, "alice"))
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["startMinute"] == TEN and body["status"] == "확정" and body["purpose"] == "스터디"


def test_non_member_cannot_book(client, people, ws):
    res = book(client, ws.id, login(client, "carol"))
    assert res.status_code == 403


def test_officer_can_book_for_any_workspace(client, people, ws):
    """임원진은 운영 목적으로 어느 활동 이름으로든 예약할 수 있다."""
    assert book(client, ws.id, login(client, "officer")).status_code == 201


def test_booking_occupies_one_slot_row_per_30_minutes(client, people, ws, db):
    book(client, ws.id, login(client, "alice"), start=TEN, end=TWELVE)  # 2시간
    slots = sorted(db.scalars(select(ReservationSlot.slot)))
    assert slots == [20, 21, 22, 23]  # 10:00~12:00 → 30분 슬롯 4칸


# --- 중복 방지 ----------------------------------------------------------


def test_exact_overlap_is_rejected(client, people, ws, other_ws):
    book(client, ws.id, login(client, "alice"))
    res = book(client, other_ws.id, login(client, "carol"))
    assert res.status_code == 409


def test_partial_overlap_is_rejected(client, people, ws, other_ws):
    book(client, ws.id, login(client, "alice"), start=TEN, end=TWELVE)
    res = book(client, other_ws.id, login(client, "carol"), start=ELEVEN, end=TWELVE)
    assert res.status_code == 409


def test_adjacent_booking_is_allowed(client, people, ws, other_ws):
    """끝나는 시각과 시작 시각이 같은 예약은 겹치지 않는다."""
    book(client, ws.id, login(client, "alice"), start=TEN, end=ELEVEN)
    res = book(client, other_ws.id, login(client, "carol"), start=ELEVEN, end=TWELVE)
    assert res.status_code == 201


def test_same_time_on_another_day_is_allowed(client, people, ws, other_ws):
    book(client, ws.id, login(client, "alice"))
    res = book(client, other_ws.id, login(client, "carol"), date="2026-12-02")
    assert res.status_code == 201


def test_rejected_booking_leaves_no_slots_behind(client, people, ws, other_ws, db):
    """409로 거부된 예약이 슬롯을 일부라도 남기면 그 시간이 영영 막힌다."""
    book(client, ws.id, login(client, "alice"), start=ELEVEN, end=TWELVE)
    book(client, other_ws.id, login(client, "carol"), start=TEN, end=TWELVE)  # 409
    slots = sorted(db.scalars(select(ReservationSlot.slot)))
    assert slots == [22, 23]  # 성공한 11:00~12:00 것만 남음


# --- 입력 검증 ----------------------------------------------------------


@pytest.mark.parametrize(
    ("start", "end"),
    [(ELEVEN, TEN), (TEN, TEN), (480, ELEVEN), (TEN, 1500), (TEN + 10, ELEVEN)],
    ids=["역전", "같음", "개방 전", "마감 후", "30분 단위 아님"],
)
def test_invalid_time_is_rejected(client, people, ws, start, end):
    assert book(client, ws.id, login(client, "alice"), start=start, end=end).status_code == 422


# --- 지난 시각 (#32) -----------------------------------------------------
# conftest 가 지금을 2026-11-20 09:00(한국 시각)으로 고정한다.


@pytest.mark.parametrize("date", ["2026-11-19", "2025-12-01"])
def test_past_date_is_rejected(client, people, ws, date):
    res = book(client, ws.id, login(client, "alice"), date=date)
    assert res.status_code == 422
    assert res.json()["detail"] == "지난 시각은 예약할 수 없음"


def test_today_started_or_past_slot_is_rejected(client, people, ws, frozen_now, monkeypatch):
    # 오늘 14:10 이면 14:00 칸은 이미 시작했으므로 막고, 14:30 칸부터 받는다(화면 기준과 같음).
    monkeypatch.setattr(reservations, "seoul_now", lambda: frozen_now.replace(hour=14, minute=10))
    head = login(client, "alice")
    assert book(client, ws.id, head, date="2026-11-20", start=840, end=870).status_code == 422
    assert book(client, ws.id, head, date="2026-11-20", start=870, end=900).status_code == 201


def test_server_uses_korean_time_not_utc(client, people, ws, monkeypatch):
    # 한국 시각 11-21 00:30 은 UTC 로는 아직 11-20 이다. 한국 기준으로 11-20 은 지난 날이어야 한다.
    monkeypatch.setattr(reservations, "seoul_now", lambda: dt.datetime(2026, 11, 21, 0, 30, tzinfo=reservations.KST))
    assert book(client, ws.id, login(client, "alice"), date="2026-11-20", start=1380, end=1410).status_code == 422


def test_cannot_move_booking_into_the_past(client, people, ws):
    head = login(client, "alice")
    rid = book(client, ws.id, head).json()["id"]
    res = client.patch(f"/api/reservations/{rid}", json={"date": "2026-11-19"}, headers=head)
    assert res.status_code == 422


def test_move_must_keep_opening_hours_and_30_minute_units(client, people, ws):
    head = login(client, "alice")
    rid = book(client, ws.id, head).json()["id"]
    for change in ({"startMinute": 420}, {"startMinute": 615}, {"endMinute": 1470}):
        assert client.patch(f"/api/reservations/{rid}", json=change, headers=head).status_code == 400, change


def test_purpose_of_past_booking_can_still_be_edited(client, people, ws, frozen_now, monkeypatch):
    head = login(client, "alice")
    rid = book(client, ws.id, head).json()["id"]  # 2026-12-01
    monkeypatch.setattr(reservations, "seoul_now", lambda: frozen_now.replace(month=12, day=5))
    assert client.patch(f"/api/reservations/{rid}", json={"purpose": "기록 정리"}, headers=head).status_code == 200


# --- 목적 가리기 --------------------------------------------------------


def test_other_teams_purpose_is_hidden(client, people, ws, other_ws):
    book(client, ws.id, login(client, "alice"), purpose="비밀 회의")
    res = client.get(f"/api/reservations?from={DATE}&to={DATE}", headers=login(client, "carol"))
    assert res.status_code == 200
    row = res.json()[0]
    assert row["purpose"] is None  # 시간·활동은 보이지만 목적은 가려짐
    assert row["workspaceName"] == "활동" and row["startMinute"] == TEN
    assert row["canEdit"] is False


def test_own_team_sees_purpose(client, people, ws):
    book(client, ws.id, login(client, "alice"), purpose="비밀 회의")
    res = client.get(f"/api/reservations?from={DATE}&to={DATE}", headers=login(client, "bob"))
    assert res.json()[0]["purpose"] == "비밀 회의"


def test_officer_sees_purpose(client, people, ws):
    book(client, ws.id, login(client, "alice"), purpose="비밀 회의")
    res = client.get(f"/api/reservations?from={DATE}&to={DATE}", headers=login(client, "officer"))
    assert res.json()[0]["purpose"] == "비밀 회의"


# --- 변경 ---------------------------------------------------------------


def test_owner_can_move_booking(client, people, ws, db):
    rid = book(client, ws.id, login(client, "alice")).json()["id"]
    res = client.patch(
        f"/api/reservations/{rid}", json={"startMinute": ELEVEN, "endMinute": TWELVE}, headers=login(client, "alice")
    )
    assert res.status_code == 200
    assert res.json()["startMinute"] == ELEVEN
    assert sorted(db.scalars(select(ReservationSlot.slot))) == [22, 23]  # 이전 슬롯 해제됨


def test_leader_can_edit_members_booking(client, people, ws):
    rid = book(client, ws.id, login(client, "bob")).json()["id"]
    res = client.patch(f"/api/reservations/{rid}", json={"purpose": "변경"}, headers=login(client, "alice"))
    assert res.status_code == 200


def test_other_member_cannot_edit(client, people, ws, other_ws):
    rid = book(client, ws.id, login(client, "alice")).json()["id"]
    res = client.patch(f"/api/reservations/{rid}", json={"purpose": "변경"}, headers=login(client, "carol"))
    assert res.status_code == 403


def test_move_into_taken_time_is_rejected(client, people, ws, other_ws):
    rid = book(client, ws.id, login(client, "alice"), start=TEN, end=ELEVEN).json()["id"]
    book(client, other_ws.id, login(client, "carol"), start=ELEVEN, end=TWELVE)
    res = client.patch(
        f"/api/reservations/{rid}", json={"startMinute": ELEVEN, "endMinute": TWELVE}, headers=login(client, "alice")
    )
    assert res.status_code == 409


# --- 취소 ---------------------------------------------------------------


def test_cancel_frees_the_time_but_keeps_the_record(client, people, ws, other_ws, db):
    rid = book(client, ws.id, login(client, "alice")).json()["id"]
    res = client.post(f"/api/reservations/{rid}/cancel", json={"reason": "일정 변경"}, headers=login(client, "alice"))
    assert res.status_code == 200
    assert res.json()["status"] == "취소" and res.json()["cancelReason"] == "일정 변경"
    assert db.scalar(select(ReservationSlot.slot)) is None  # 시간은 해제
    # 같은 시간을 다른 팀이 예약할 수 있다
    assert book(client, other_ws.id, login(client, "carol")).status_code == 201


def test_cancelled_booking_is_hidden_by_default(client, people, ws):
    rid = book(client, ws.id, login(client, "alice")).json()["id"]
    client.post(f"/api/reservations/{rid}/cancel", json={"reason": "x"}, headers=login(client, "alice"))
    head = login(client, "alice")
    assert client.get(f"/api/reservations?from={DATE}&to={DATE}", headers=head).json() == []
    with_cancelled = client.get(
        f"/api/reservations?from={DATE}&to={DATE}&includeCancelled=true", headers=head
    ).json()
    assert len(with_cancelled) == 1 and with_cancelled[0]["status"] == "취소"


def test_cannot_cancel_twice(client, people, ws):
    rid = book(client, ws.id, login(client, "alice")).json()["id"]
    head = login(client, "alice")
    client.post(f"/api/reservations/{rid}/cancel", json={"reason": "x"}, headers=head)
    res = client.post(f"/api/reservations/{rid}/cancel", json={"reason": "y"}, headers=head)
    assert res.status_code == 400


def test_cannot_edit_cancelled_booking(client, people, ws):
    rid = book(client, ws.id, login(client, "alice")).json()["id"]
    head = login(client, "alice")
    client.post(f"/api/reservations/{rid}/cancel", json={"reason": "x"}, headers=head)
    assert client.patch(f"/api/reservations/{rid}", json={"purpose": "z"}, headers=head).status_code == 400


def test_unknown_reservation_returns_404(client, people):
    res = client.post("/api/reservations/9999/cancel", json={"reason": "x"}, headers=login(client, "alice"))
    assert res.status_code == 404
