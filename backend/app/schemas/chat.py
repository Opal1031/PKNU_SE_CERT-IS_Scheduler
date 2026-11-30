"""채팅방·메시지·태그 요청·응답 스키마."""

from pydantic import Field

from app.schemas.common import CamelModel, UTCDateTime


class RoomCreate(CamelModel):
    """채팅방 생성. 참여자를 비우면 활동 구성원 전원이 들어간다."""

    name: str = Field(min_length=1, max_length=100)
    member_ids: list[int] = []
    tag_ids: list[int] = []


class RoomUpdate(CamelModel):
    """채팅방 수정. 보낸 항목만 바꾼다."""

    name: str | None = Field(default=None, min_length=1, max_length=100)
    member_ids: list[int] | None = None
    tag_ids: list[int] | None = None
    archived: bool | None = None


class RoomOut(CamelModel):
    """채팅방 응답."""

    id: int
    workspace_id: int
    name: str
    archived: bool
    member_ids: list[int]
    tag_ids: list[int]
    created_by: int
    created_at: UTCDateTime


class MessageCreate(CamelModel):
    """메시지 전송(REST). WebSocket 으로도 같은 형식을 보낸다."""

    body: str = Field(min_length=1, max_length=4000)


class MessageOut(CamelModel):
    """메시지 한 건."""

    id: int
    room_id: int
    author_id: int
    body: str
    created_at: UTCDateTime


class TagGroupCreate(CamelModel):
    name: str = Field(min_length=1, max_length=50)
    # 비워 두면 맨 뒤에 붙는다. 순서를 바꾼 뒤 새로 만든 항목이 중간에 끼지 않게 하기 위함이다.
    position: int | None = None


class TagCreate(CamelModel):
    name: str = Field(min_length=1, max_length=50)
    position: int | None = None


class TagRename(CamelModel):
    """태그 그룹·태그 이름 변경."""

    name: str = Field(min_length=1, max_length=50)


class TagGroupOrder(CamelModel):
    """활동의 태그 그룹 순서. 그 활동의 그룹 ID를 빠짐없이 원하는 순서대로 보낸다."""

    group_ids: list[int]


class TagOrder(CamelModel):
    """그룹 안 태그 순서. 그 그룹의 태그 ID를 빠짐없이 원하는 순서대로 보낸다."""

    tag_ids: list[int]


class TagOut(CamelModel):
    id: int
    group_id: int
    name: str
    position: int


class TagGroupOut(CamelModel):
    id: int
    workspace_id: int
    name: str
    position: int
    tags: list[TagOut]
