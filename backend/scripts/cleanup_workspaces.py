"""점검용으로 만든 활동을 운영 DB에서 완전히 지운다 (#34).

API에는 활동 삭제가 없고 보관만 있다. 점검·시연 준비 중에 만든 활동을 발표 화면에서
치우려고 만든 운영 도구다. 기본은 **확인만 하고 아무것도 지우지 않는다(dry-run)**.

    cd backend
    python scripts/cleanup_workspaces.py --id 6 --id 7           # 지울 내용 확인만
    python scripts/cleanup_workspaces.py --id 6 --id 7 --apply   # 실제로 삭제

안전장치
- 지울 활동 ID를 직접 지정해야 한다(패턴으로 고르지 않음).
- 이름이 '-삭제예정' 으로 끝나는 활동만 지운다. 다른 활동을 지우려면 --any-name 이 필요하다.
- 한 트랜잭션으로 지운다. 중간에 실패하면 아무것도 지워지지 않는다.

DB 주소는 backend/.env 의 DATABASE_URL(없으면 환경 변수)을 쓴다. 비밀 값은 출력하지 않는다.
"""

import argparse
import os
import pathlib
import sys

BACKEND = pathlib.Path(__file__).resolve().parents[1]
MARK = "-삭제예정"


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


def main() -> int:
    parser = argparse.ArgumentParser(description="점검용 활동을 운영 DB에서 완전히 지운다(기본은 확인만).")
    parser.add_argument("--id", dest="ids", type=int, action="append", required=True, help="지울 활동 ID(여러 번)")
    parser.add_argument("--apply", action="store_true", help="실제로 삭제한다. 없으면 확인만 한다")
    parser.add_argument("--any-name", action="store_true", help=f"이름이 '{MARK}' 로 끝나지 않아도 지운다")
    args = parser.parse_args()

    load_env()
    sys.path.insert(0, str(BACKEND))
    from sqlalchemy import delete, func, select

    from app.db.session import SessionLocal, engine
    from app.models import (
        ChatRoom,
        ChatRoomMember,
        Document,
        DocumentVersion,
        Event,
        EventAssignee,
        Message,
        Reservation,
        ReservationSlot,
        Tag,
        TagGroup,
        Workspace,
        WorkspaceApplication,
        WorkspaceMember,
        chat_room_tags,
    )

    print(f"DB: {engine.url.render_as_string(hide_password=True)}")
    with SessionLocal() as db:
        found = {ws.id: ws for ws in db.scalars(select(Workspace).where(Workspace.id.in_(args.ids)))}
        missing = sorted(set(args.ids) - set(found))
        if missing:
            print(f"없는 활동 ID: {missing} — 아무것도 지우지 않음")
            return 1
        unmarked = [ws for ws in found.values() if not ws.name.endswith(MARK)]
        if unmarked and not args.any_name:
            names = ", ".join(f"{ws.id}:{ws.name}" for ws in unmarked)
            print(f"이름이 '{MARK}' 로 끝나지 않는 활동이 있음({names}) — 확실하면 --any-name 을 붙여 다시 실행")
            return 1

        # 지울 ID를 먼저 목록으로 받아 둔다. MySQL은 지우는 테이블을 같은 문장의 하위 질의에서
        # 다시 읽는 것을 막기 때문이다(오류 1093). 점검용 활동 몇 개라 목록이 작다.
        ids = list(found)
        rooms = list(db.scalars(select(ChatRoom.id).where(ChatRoom.workspace_id.in_(ids))))
        documents = list(db.scalars(select(Document.id).where(Document.room_id.in_(rooms))))
        events = list(db.scalars(select(Event.id).where(Event.workspace_id.in_(ids))))
        reservations = list(db.scalars(select(Reservation.id).where(Reservation.workspace_id.in_(ids))))
        groups = list(db.scalars(select(TagGroup.id).where(TagGroup.workspace_id.in_(ids))))
        tags = list(db.scalars(select(Tag.id).where(Tag.group_id.in_(groups))))

        # 자식 → 부모 순서. 외래 키 CASCADE 에 기대지 않고 명시적으로 지운다.
        steps = [
            ("방 태그 연결", chat_room_tags, chat_room_tags.c.room_id.in_(rooms)),
            ("회의록 이력", DocumentVersion, DocumentVersion.document_id.in_(documents)),
            ("회의록", Document, Document.id.in_(documents)),
            ("메시지", Message, Message.room_id.in_(rooms)),
            ("방 참여자", ChatRoomMember, ChatRoomMember.room_id.in_(rooms)),
            ("방", ChatRoom, ChatRoom.id.in_(rooms)),
            ("태그", Tag, Tag.id.in_(tags)),
            ("태그 그룹", TagGroup, TagGroup.id.in_(groups)),
            ("일정 담당자", EventAssignee, EventAssignee.event_id.in_(events)),
            ("일정", Event, Event.id.in_(events)),
            ("예약 시간칸", ReservationSlot, ReservationSlot.reservation_id.in_(reservations)),
            ("예약(취소 포함)", Reservation, Reservation.id.in_(reservations)),
            ("참가 신청", WorkspaceApplication, WorkspaceApplication.workspace_id.in_(ids)),
            ("구성원", WorkspaceMember, WorkspaceMember.workspace_id.in_(ids)),
            ("활동", Workspace, Workspace.id.in_(ids)),
        ]

        print("\n지울 활동:")
        for ws in found.values():
            print(f"  - {ws.id}: {ws.name} (상태 {ws.status})")
        print("\n함께 지워지는 행:")
        counts = []
        for label, table, where in steps:
            target = table if hasattr(table, "c") else table.__table__
            count = db.scalar(select(func.count()).select_from(target).where(where))
            counts.append((label, target, where, count))
            print(f"  {label:<14} {count:>5}")

        if not args.apply:
            print("\n확인만 했음(dry-run). 실제로 지우려면 --apply 를 붙여 다시 실행.")
            return 0

        for _label, target, where, _count in counts:
            db.execute(delete(target).where(where))
        db.commit()
        left = db.scalar(select(func.count()).select_from(Workspace).where(Workspace.id.in_(ids)))
        print(f"\n삭제 완료. 남은 대상 활동: {left}개")
        return 0


if __name__ == "__main__":
    sys.exit(main())
