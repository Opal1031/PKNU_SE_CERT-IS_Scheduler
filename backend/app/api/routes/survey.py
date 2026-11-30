"""설문 결과를 바탕으로 한 후속 질문. API 키와 대화는 서버에 저장하지 않는다.

키·모델·주소·대기 시간은 app.core.config.settings 에서 읽는다(OPENAI_* 환경 변수).
요금 폭주를 막기 위해 사용자별 하루 질문 수를 audit_logs 에 남기고 한도(AI_DAILY_LIMIT)를 넘으면 429.
"""

import datetime as dt
import json
from pathlib import Path
from typing import Literal
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, StrictInt
from sqlalchemy import func, select

from app.api.deps import DB, CurrentUser
from app.core.config import settings
from app.models import AuditLog

router = APIRouter(prefix="/api/ai", tags=["AI"])
FIELDS = ["웹 보안", "리버싱", "시스템 보안", "디지털 포렌식", "암호학"]
APP_DIR = Path(__file__).resolve().parents[2]
QUESTIONS = json.loads((APP_DIR / "survey_data.json").read_text(encoding="utf-8-sig"))
SKILL = (APP_DIR / "ai" / "SKILL.md").read_text(encoding="utf-8")
EXAMPLES = [line[2:] for line in SKILL.split("## 예시 질문", 1)[1].splitlines() if line.startswith("- ")]
USAGE_ACTION = "AI 설문 질문"
KST = dt.timezone(dt.timedelta(hours=9), "KST")


def _today_start_utc() -> dt.datetime:
    """한국 시각 오늘 0시를 DB 저장 형식(시간대 없는 UTC)으로. 하루 한도의 기준."""
    now = dt.datetime.now(KST)
    return now.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(dt.UTC).replace(tzinfo=None)


def _used_today(db: DB, user_id: int) -> int:
    return db.scalar(
        select(func.count(AuditLog.id)).where(
            AuditLog.user_id == user_id, AuditLog.action == USAGE_ACTION, AuditLog.created_at >= _today_start_utc()
        )
    )


class Message(BaseModel):
    role: str
    content: str = Field(min_length=1, max_length=1000)


class Activity(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    type: Literal["project", "study"]
    field: str = Field(max_length=30)
    status: Literal["계획", "진행 중", "보류"]
    goal: str = Field(max_length=500)


class SurveyChatRequest(BaseModel):
    answers: list[StrictInt | None] = Field(min_length=15, max_length=15)
    messages: list[Message] = Field(min_length=1, max_length=10)
    activities: list[Activity] = Field(max_length=100)


@router.get("/survey/examples")
def survey_examples(user: CurrentUser) -> dict[str, list[str]]:
    return {"questions": EXAMPLES}


@router.post("/survey/chat")
def survey_chat(payload: SurveyChatRequest, db: DB, user: CurrentUser) -> dict[str, str]:
    if any(answer is not None and (type(answer) is not int or not 0 <= answer <= 4) for answer in payload.answers):
        raise HTTPException(422, "설문 응답이 올바르지 않음")
    if any(
        message.role != ("user" if i % 2 == 0 else "assistant") for i, message in enumerate(payload.messages)
    ) or payload.messages[-1].role != "user":
        raise HTTPException(422, "대화 순서가 올바르지 않음")
    key = settings.openai_api_key
    if not key:
        raise HTTPException(503, "AI 서비스가 설정되지 않았어요.")
    if _used_today(db, user.id) >= settings.ai_daily_limit:
        raise HTTPException(429, f"오늘 AI 질문 한도({settings.ai_daily_limit}회)를 다 썼어요. 내일 다시 이용해주세요.")
    scores = {
        field: sum((answer or 0) * question["weights"][index]
                   for answer, question in zip(payload.answers, QUESTIONS, strict=True))
        for index, field in enumerate(FIELDS)
    }
    survey = [{"number": i + 1, "question": question["text"], "answer": answer,
               "weights": dict(zip(FIELDS, question["weights"], strict=True))}
              for i, (question, answer) in enumerate(zip(QUESTIONS, payload.answers, strict=True))]
    body = json.dumps({
        "model": settings.openai_model,
        "store": False,
        "max_output_tokens": 500,
        "instructions": SKILL,
        "input": [{"role": "user", "content": json.dumps({
            "scores": scores, "survey": survey,
            "activities_source": "사용자의 현재 화면에 있는 미완료 활동 목록; 서버 DB의 최신 상태는 검증하지 않음",
            "activities": [activity.model_dump() for activity in payload.activities],
        }, ensure_ascii=False)}]
        + [message.model_dump() for message in payload.messages],
    }).encode()
    base_url = (settings.openai_base_url or "https://api.openai.com/v1").rstrip("/")
    request = Request(f"{base_url}/responses", data=body, headers={
        "Authorization": f"Bearer {key}", "Content-Type": "application/json"
    })
    try:
        with urlopen(request, timeout=settings.openai_timeout_seconds) as response:
            result = json.load(response)
    except (HTTPError, URLError, TimeoutError, ValueError):
        # ValueError: 응답이 JSON 이 아닐 때(json.JSONDecodeError 포함)
        raise HTTPException(502, "AI 응답을 가져오지 못했어요. 잠시 후 다시 시도해주세요.") from None
    answer = "".join(part.get("text", "") for item in result.get("output", [])
                     for part in item.get("content", []) if part.get("type") == "output_text").strip()
    if not answer:
        raise HTTPException(502, "AI 응답이 비어 있어요. 다시 시도해주세요.")
    # 답을 받은 호출만 한도에 센다(실패한 호출로 사용자의 하루 한도를 깎지 않는다).
    db.add(AuditLog(user_id=user.id, action=USAGE_ACTION, target_type="ai", target_id=settings.openai_model))
    db.commit()
    return {"answer": answer}
