"""설문 결과를 바탕으로 한 후속 질문. API 키와 대화는 서버에 저장하지 않는다."""

import json
import os
from pathlib import Path
from typing import Literal
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, StrictInt

from app.api.deps import CurrentUser

router = APIRouter(prefix="/api/ai", tags=["AI"])
FIELDS = ["웹 보안", "리버싱", "시스템 보안", "디지털 포렌식", "암호학"]
APP_DIR = Path(__file__).resolve().parents[2]
QUESTIONS = json.loads((APP_DIR / "survey_data.json").read_text(encoding="utf-8-sig"))
SKILL = (APP_DIR / "ai" / "SKILL.md").read_text(encoding="utf-8")
EXAMPLES = [line[2:] for line in SKILL.split("## 예시 질문", 1)[1].splitlines() if line.startswith("- ")]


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
def survey_chat(payload: SurveyChatRequest, user: CurrentUser) -> dict[str, str]:
    if any(answer is not None and (type(answer) is not int or not 0 <= answer <= 4) for answer in payload.answers):
        raise HTTPException(422, "설문 응답이 올바르지 않음")
    if any(
        message.role != ("user" if i % 2 == 0 else "assistant") for i, message in enumerate(payload.messages)
    ) or payload.messages[-1].role != "user":
        raise HTTPException(422, "대화 순서가 올바르지 않음")
    key = os.getenv("OPENAI_API_KEY")
    if not key:
        raise HTTPException(503, "AI 서비스가 설정되지 않았어요.")
    scores = {
        field: sum((answer or 0) * question["weights"][index]
                   for answer, question in zip(payload.answers, QUESTIONS, strict=True))
        for index, field in enumerate(FIELDS)
    }
    survey = [{"number": i + 1, "question": question["text"], "answer": answer,
               "weights": dict(zip(FIELDS, question["weights"], strict=True))}
              for i, (question, answer) in enumerate(zip(QUESTIONS, payload.answers, strict=True))]
    body = json.dumps({
        "model": os.getenv("OPENAI_MODEL", "gpt-4.1-mini"),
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
    request = Request("https://api.openai.com/v1/responses", data=body, headers={
        "Authorization": f"Bearer {key}", "Content-Type": "application/json"
    })
    try:
        with urlopen(request, timeout=25) as response:
            result = json.load(response)
    except (HTTPError, URLError, TimeoutError):
        raise HTTPException(502, "AI 응답을 가져오지 못했어요. 잠시 후 다시 시도해주세요.") from None
    answer = "".join(part.get("text", "") for item in result.get("output", [])
                     for part in item.get("content", []) if part.get("type") == "output_text").strip()
    if not answer:
        raise HTTPException(502, "AI 응답이 비어 있어요. 다시 시도해주세요.")
    return {"answer": answer}
