"""AI 보안 분야 탐색 설문(#10, #11). API 키와 대화는 서버에 저장하지 않는다.

- 대화형 설문: 앞선 답을 보고 AI가 다음 질문을 만들고(QUESTION_SKILL.md), 충분히 물으면 분야를 추천한다.
- 후속 질문: 설문 결과(대화형 또는 기본 15문항)를 두고 자유롭게 묻는다(SKILL.md).
- 기본 15문항 설문(survey_data.json)과 점수 계산은 화면에 있다. 키가 없거나 AI가 실패할 때 쓰는 대안이다.

키·모델·주소·대기 시간은 app.core.config.settings 에서 읽는다(OPENAI_* 환경 변수).
요금 폭주를 막기 위해 답을 받은 AI 호출을 audit_logs 에 남기고, 사용자별 하루 합계가
한도(AI_DAILY_LIMIT)를 넘으면 429.
"""

import copy
import datetime as dt
import json
from pathlib import Path
from typing import Any, Literal
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, StrictInt, ValidationError, field_validator, model_validator
from sqlalchemy import func, select

from app.api.deps import DB, CurrentUser
from app.core.config import settings
from app.models import AuditLog

router = APIRouter(prefix="/api/ai", tags=["AI"])
FIELDS = ["웹 보안", "리버싱", "시스템 보안", "디지털 포렌식", "암호학"]
UNKNOWN = "잘 모르겠다"
MIN_QUESTIONS = 5  # 이보다 적게 물으면 추천하지 않는다.
MAX_QUESTIONS = 8  # 이만큼 물으면 반드시 추천한다.
APP_DIR = Path(__file__).resolve().parents[2]
QUESTIONS = json.loads((APP_DIR / "survey_data.json").read_text(encoding="utf-8-sig"))
SKILL = (APP_DIR / "ai" / "SKILL.md").read_text(encoding="utf-8")
QUESTION_SKILL = (APP_DIR / "ai" / "QUESTION_SKILL.md").read_text(encoding="utf-8")
EXAMPLES = [line[2:] for line in SKILL.split("## 예시 질문", 1)[1].splitlines() if line.startswith("- ")]
CHAT_ACTION = "AI 설문 질문"  # 후속 질문 1회
NEXT_ACTION = "AI 설문 문항"  # 대화형 설문의 질문 생성·추천 1회
USAGE_ACTIONS = (CHAT_ACTION, NEXT_ACTION)  # 둘을 합쳐 하루 한도에 센다.
KST = dt.timezone(dt.timedelta(hours=9), "KST")


def _today_start_utc() -> dt.datetime:
    """한국 시각 오늘 0시를 DB 저장 형식(시간대 없는 UTC)으로. 하루 한도의 기준."""
    now = dt.datetime.now(KST)
    return now.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(dt.UTC).replace(tzinfo=None)


def _used_today(db: DB, user_id: int) -> int:
    return db.scalar(
        select(func.count(AuditLog.id)).where(
            AuditLog.user_id == user_id,
            AuditLog.action.in_(USAGE_ACTIONS),
            AuditLog.created_at >= _today_start_utc(),
        )
    )


def _check_quota(db: DB, user_id: int) -> str:
    """키와 하루 한도를 확인하고 키를 돌려준다."""
    key = settings.openai_api_key
    if not key:
        raise HTTPException(503, "AI 서비스가 설정되지 않았어요.")
    if _used_today(db, user_id) >= settings.ai_daily_limit:
        raise HTTPException(429, f"오늘 AI 사용 한도({settings.ai_daily_limit}회)를 다 썼어요. 내일 다시 이용해주세요.")
    return key


def _record(db: DB, user_id: int, action: str) -> None:
    # 답을 받은 호출만 한도에 센다(실패한 호출로 사용자의 하루 한도를 깎지 않는다).
    db.add(AuditLog(user_id=user_id, action=action, target_type="ai", target_id=settings.openai_model))
    db.commit()


def _call_openai(key: str, body: dict[str, Any]) -> str:
    """Responses API 를 불러 출력 글자를 돌려준다. 네트워크·형식 오류는 502."""
    base_url = (settings.openai_base_url or "https://api.openai.com/v1").rstrip("/")
    request = Request(
        f"{base_url}/responses",
        data=json.dumps({"model": settings.openai_model, "store": False, **body}).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    try:
        with urlopen(request, timeout=settings.openai_timeout_seconds) as response:
            result = json.load(response)
    except (HTTPError, URLError, TimeoutError, ValueError):
        # ValueError: 응답이 JSON 이 아닐 때(json.JSONDecodeError 포함)
        raise HTTPException(502, "AI 응답을 가져오지 못했어요. 잠시 후 다시 시도해주세요.") from None
    return "".join(
        part.get("text", "")
        for item in result.get("output", [])
        for part in item.get("content", [])
        if part.get("type") == "output_text"
    ).strip()


# ---------- 요청·응답 모델 ----------


class Message(BaseModel):
    role: str
    content: str = Field(min_length=1, max_length=1000)


class Activity(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    type: Literal["project", "study"]
    field: str = Field(max_length=30)
    status: Literal["계획", "진행 중", "보류"]
    goal: str = Field(max_length=500)
    joined: bool = False  # 이미 참여 중인 활동. AI가 새로 추천하지 않는다.


class Turn(BaseModel):
    """대화형 설문의 한 문답. 질문과 선택지는 앞서 AI가 만든 것이다."""

    question: str = Field(min_length=1, max_length=300)
    choices: list[str] = Field(min_length=2, max_length=6)
    answer: str = Field(min_length=1, max_length=100)

    @field_validator("choices")
    @classmethod
    def _choices(cls, choices: list[str]) -> list[str]:
        if any(not c.strip() or len(c) > 100 for c in choices):
            raise ValueError("선택지가 올바르지 않음")
        return choices

    @model_validator(mode="after")
    def _answer_in_choices(self) -> "Turn":
        if self.answer != UNKNOWN and self.answer not in self.choices:
            raise ValueError("답이 선택지에 없음")
        return self


class Choice(BaseModel):
    text: str = Field(min_length=1, max_length=100)
    field: Literal["웹 보안", "리버싱", "시스템 보안", "디지털 포렌식", "암호학"]


class Question(BaseModel):
    """AI가 만든 질문. 선택지마다 어느 분야 성향을 드러내는지 함께 받는다(화면에는 글만 보낸다)."""

    text: str = Field(min_length=1, max_length=300)
    choices: list[Choice] = Field(min_length=3, max_length=5)


class FieldScore(BaseModel):
    name: Literal["웹 보안", "리버싱", "시스템 보안", "디지털 포렌식", "암호학"]
    score: int = Field(ge=0, le=100)
    reason: str = Field(min_length=1, max_length=400)


class Pick(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    reason: str = Field(min_length=1, max_length=300)


class Recommendation(BaseModel):
    summary: str = Field(min_length=1, max_length=600)
    fields: list[FieldScore] = Field(min_length=5, max_length=5)
    # 개수가 넘치면 거절하지 않고 앞에서부터 자른다(모델이 하나 더 내는 일이 흔하다).
    next_steps: list[str] = Field(min_length=1, max_length=10)
    activities: list[Pick] = Field(default_factory=list, max_length=20)

    @field_validator("fields")
    @classmethod
    def _all_fields(cls, fields: list[FieldScore]) -> list[FieldScore]:
        if sorted(f.name for f in fields) != sorted(FIELDS):
            raise ValueError("다섯 분야가 한 번씩 있어야 함")
        return sorted(fields, key=lambda f: (-f.score, FIELDS.index(f.name)))

    @field_validator("next_steps")
    @classmethod
    def _steps(cls, steps: list[str]) -> list[str]:
        if any(not s.strip() or len(s) > 200 for s in steps):
            raise ValueError("다음 할 일이 올바르지 않음")
        return steps[:4]


class NextRequest(BaseModel):
    turns: list[Turn] = Field(max_length=MAX_QUESTIONS)
    activities: list[Activity] = Field(default_factory=list, max_length=100)


class SurveyChatRequest(BaseModel):
    """기본 15문항(answers) 또는 대화형 설문(dialogue + recommendation) 중 하나의 결과를 두고 묻는다."""

    answers: list[StrictInt | None] | None = Field(default=None, min_length=15, max_length=15)
    dialogue: list[Turn] | None = Field(default=None, min_length=1, max_length=MAX_QUESTIONS)
    recommendation: Recommendation | None = None
    messages: list[Message] = Field(min_length=1, max_length=10)
    activities: list[Activity] = Field(max_length=100)

    @model_validator(mode="after")
    def _one_survey(self) -> "SurveyChatRequest":
        fixed = self.answers is not None
        has_dynamic = self.dialogue is not None or self.recommendation is not None
        complete = self.dialogue is not None and self.recommendation is not None
        if fixed == has_dynamic or (has_dynamic and not complete):
            raise ValueError("answers 또는 dialogue+recommendation 중 하나만 보내야 함")
        return self


# ---------- 대화형 설문 ----------

_QUESTION_SCHEMA = {
    "type": "object",
    "properties": {
        "text": {"type": "string"},
        "choices": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"text": {"type": "string"}, "field": {"type": "string", "enum": FIELDS}},
                "required": ["text", "field"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["text", "choices"],
    "additionalProperties": False,
}
_RECOMMEND_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "fields": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "enum": FIELDS},
                    "score": {"type": "integer"},
                    "reason": {"type": "string"},
                },
                "required": ["name", "score", "reason"],
                "additionalProperties": False,
            },
        },
        "next_steps": {"type": "array", "items": {"type": "string"}},
        "activities": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"name": {"type": "string"}, "reason": {"type": "string"}},
                "required": ["name", "reason"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["summary", "fields", "next_steps", "activities"],
    "additionalProperties": False,
}
_NULL = {"type": "null"}
TASKS = {
    # 모드별로 모델에게 주는 이번 할 일
    "question": "아직 추천하지 말고 다음 질문 하나를 만드세요. 예·아니요로 답하는 질문은 안 됩니다. "
    "done=false, recommendation=null.",
    "either": "앞선 분야가 뚜렷하게 갈렸으면 done=true 와 recommendation 을, "
    "아니면 done=false 와 다음 question 을 주세요.",
    "recommend": "질문은 끝났습니다. done=true 와 recommendation 을 주세요. question=null.",
}


def _properties(mode: str, open_names: list[str]) -> dict[str, Any]:
    """모드별 출력 스키마(done·question·recommendation).

    추천 활동 이름은 아직 참여하지 않은 활동 중에서만 고르게 한다(enum).
    """
    rec = copy.deepcopy(_RECOMMEND_SCHEMA)
    if open_names:
        rec["properties"]["activities"]["items"]["properties"]["name"] = {"type": "string", "enum": open_names}
    if mode == "question":
        return {"done": {"type": "boolean", "enum": [False]}, "question": _QUESTION_SCHEMA, "recommendation": _NULL}
    if mode == "recommend":
        return {"done": {"type": "boolean", "enum": [True]}, "question": _NULL, "recommendation": rec}
    return {
        "done": {"type": "boolean"},
        "question": {"anyOf": [_QUESTION_SCHEMA, _NULL]},
        "recommendation": {"anyOf": [rec, _NULL]},
    }


def _mode(asked: int) -> str:
    if asked < MIN_QUESTIONS:
        return "question"
    return "recommend" if asked >= MAX_QUESTIONS else "either"


def _clean_question(raw: Any, turns: list[Turn]) -> dict[str, Any]:
    """질문을 검사하고 다듬는다. 선택지 중복과 '잘 모르겠다'(화면이 붙임)는 뺀다.

    선택지마다 가리키는 분야가 모두 달라야 한다. 그래야 답이 분야를 가른다
    ("네 / 아니요 / 가끔" 같은 예·아니요 선택지는 여기서 걸러져 다시 받는다).
    """
    question = Question.model_validate(raw)
    choices: list[str] = []
    fields: list[str] = []
    for choice in question.choices:
        text = choice.text.strip()
        if text and text != UNKNOWN and text not in choices:
            choices.append(text)
            fields.append(choice.field)
    text = question.text.strip()
    if len(choices) < 3 or len(set(fields)) != len(fields) or not text or any(t.question == text for t in turns):
        raise ValueError("질문이 올바르지 않음")
    return {"text": text, "choices": choices}


def _clean_recommendation(raw: Any, activities: list[Activity]) -> dict[str, Any]:
    """추천을 검사한다. 활동은 보낸 목록에 있고 아직 참여하지 않은 것만 남긴다."""
    rec = Recommendation.model_validate(raw)
    open_names = {a.name for a in activities if not a.joined}
    picks: list[Pick] = []
    for pick in rec.activities:
        if pick.name in open_names and all(p.name != pick.name for p in picks):
            picks.append(pick)
    if not picks:
        # 모델이 하나도 고르지 않으면 1·2위 분야와 같은 분야의 활동을 대신 넣는다(실제 서비스에서 자주 비었음).
        for top in [f for f in rec.fields[:2] if f.score > 0]:
            for a in activities:
                if not a.joined and a.field == top.name and all(p.name != a.name for p in picks):
                    picks.append(Pick(name=a.name, reason=f"추천 분야인 {top.name} 분야의 활동이에요."))
    rec.activities = picks[:3]
    return rec.model_dump()


@router.get("/status")
def ai_status(db: DB, user: CurrentUser) -> dict[str, Any]:
    """화면이 대화형 설문을 쓸지(키 있음) 기본 설문으로 바로 갈지 정하는 데 쓴다."""
    return {
        "enabled": settings.openai_api_key is not None,
        "used": _used_today(db, user.id),
        "limit": settings.ai_daily_limit,
        "minQuestions": MIN_QUESTIONS,
        "maxQuestions": MAX_QUESTIONS,
    }


@router.post("/survey/next")
def survey_next(payload: NextRequest, db: DB, user: CurrentUser) -> dict[str, Any]:
    key = _check_quota(db, user.id)
    asked = len(payload.turns)
    mode = _mode(asked)
    open_names = list(dict.fromkeys(a.name for a in payload.activities if not a.joined))
    properties, task = _properties(mode, open_names), TASKS[mode]
    context = {
        "task": task,
        "asked": asked,
        "min_questions": MIN_QUESTIONS,
        "max_questions": MAX_QUESTIONS,
        "turns": [t.model_dump() for t in payload.turns],
        "activities_source": "사용자의 현재 화면에 있는 미완료 활동 목록; 서버 DB의 최신 상태는 검증하지 않음",
        "activities": [a.model_dump() for a in payload.activities],
    }
    body = {
        "instructions": QUESTION_SKILL,
        "max_output_tokens": 1500 if mode != "question" else 500,
        "input": [{"role": "user", "content": json.dumps(context, ensure_ascii=False)}],
        "text": {
            "format": {
                "type": "json_schema",
                "name": f"survey_{mode}",
                "strict": True,
                "schema": {
                    "type": "object",
                    "properties": properties,
                    "required": list(properties),
                    "additionalProperties": False,
                },
            }
        },
    }
    # 형식이 맞지 않는 답은 한 번 더 받아 본다. 두 번 다 틀리면 502(화면은 기본 설문을 권한다).
    for _ in range(2):
        try:
            data = json.loads(_call_openai(key, body))
            if data.get("done"):
                if mode == "question":
                    raise ValueError("아직 추천할 때가 아님")
                result = {"done": True, "recommendation": _clean_recommendation(data.get("recommendation"),
                                                                                payload.activities)}
            else:
                if mode == "recommend":
                    raise ValueError("이제 추천해야 함")
                question = _clean_question(data.get("question"), payload.turns)
                result = {"done": False, "question": question, "asked": asked, "max": MAX_QUESTIONS}
        except (ValueError, ValidationError, AttributeError, TypeError):
            continue
        _record(db, user.id, NEXT_ACTION)
        return result
    raise HTTPException(502, "AI가 올바른 질문을 만들지 못했어요. 다시 시도하거나 기본 설문을 이용해주세요.")


# ---------- 후속 질문 ----------


@router.get("/survey/examples")
def survey_examples(user: CurrentUser) -> dict[str, list[str]]:
    return {"questions": EXAMPLES}


@router.post("/survey/chat")
def survey_chat(payload: SurveyChatRequest, db: DB, user: CurrentUser) -> dict[str, str]:
    if payload.answers is not None and any(
        answer is not None and not 0 <= answer <= 4 for answer in payload.answers
    ):
        raise HTTPException(422, "설문 응답이 올바르지 않음")
    if any(
        message.role != ("user" if i % 2 == 0 else "assistant") for i, message in enumerate(payload.messages)
    ) or payload.messages[-1].role != "user":
        raise HTTPException(422, "대화 순서가 올바르지 않음")
    key = _check_quota(db, user.id)
    context: dict[str, Any] = {}
    if payload.answers is not None:
        scores = {
            field: sum((answer or 0) * question["weights"][index]
                       for answer, question in zip(payload.answers, QUESTIONS, strict=True))
            for index, field in enumerate(FIELDS)
        }
        survey = [{"number": i + 1, "question": question["text"], "answer": answer,
                   "weights": dict(zip(FIELDS, question["weights"], strict=True))}
                  for i, (question, answer) in enumerate(zip(QUESTIONS, payload.answers, strict=True))]
        context = {"survey_type": "fixed", "scores": scores, "survey": survey}
    else:
        context = {
            "survey_type": "dynamic",
            "dialogue": [t.model_dump() for t in payload.dialogue or []],
            "recommendation": payload.recommendation.model_dump() if payload.recommendation else None,
        }
    context["activities_source"] = "사용자의 현재 화면에 있는 미완료 활동 목록; 서버 DB의 최신 상태는 검증하지 않음"
    context["activities"] = [activity.model_dump() for activity in payload.activities]
    answer = _call_openai(key, {
        "max_output_tokens": 700,
        "instructions": SKILL,
        "input": [{"role": "user", "content": json.dumps(context, ensure_ascii=False)}]
        + [message.model_dump() for message in payload.messages],
    })
    if not answer:
        raise HTTPException(502, "AI 응답이 비어 있어요. 다시 시도해주세요.")
    _record(db, user.id, CHAT_ACTION)
    return {"answer": answer}
