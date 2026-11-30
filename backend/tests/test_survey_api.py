"""OpenAI 호출은 가짜 응답으로 대체해 인증, 입력 검사, 출력 처리를 확인한다."""

import dataclasses
import json

import pytest

from app.api.routes import survey
from app.core.config import settings
from tests.support import login


def use_settings(monkeypatch, **changes):
    """설정 객체는 바꿀 수 없으므로(frozen) 값을 바꾼 사본을 survey 모듈에 끼운다."""
    monkeypatch.setattr(survey, "settings", dataclasses.replace(settings, **changes))


def test_survey_chat(client, people, monkeypatch):
    body = {
        "answers": [4] * 15,
        "messages": [{"role": "user", "content": "어디부터 시작하나요?"}],
        "activities": [{"name": "웹 보안 스터디", "type": "study", "field": "웹 보안",
                        "status": "진행 중", "goal": "기초 학습"}],
    }
    assert client.post("/api/ai/survey/chat", json=body).status_code == 401
    headers = login(client, "alice")
    assert len(client.get("/api/ai/survey/examples", headers=headers).json()["questions"]) == 30
    use_settings(monkeypatch, openai_api_key=None)
    assert client.post("/api/ai/survey/chat", json=body, headers=headers).status_code == 503
    use_settings(monkeypatch, openai_api_key="test-key", openai_model="test-model", openai_timeout_seconds=7.0)

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def read(self, *_):
            return json.dumps({
                "output": [{"content": [{"type": "output_text", "text": "기초부터 시작하세요."}]}]
            }).encode()

    def fake_urlopen(request, timeout):
        assert request.get_header("Authorization") == "Bearer test-key"
        sent = json.loads(request.data)
        assert sent["store"] is False
        assert sent["model"] == "test-model"
        assert request.full_url == "https://api.openai.com/v1/responses"
        context = json.loads(sent["input"][0]["content"])
        assert context["scores"] == dict.fromkeys(survey.FIELDS, 36)
        assert context["survey"][0]["answer"] == 4 and context["survey_type"] == "fixed"
        assert context["survey"][0]["weights"]["웹 보안"] == 2
        assert context["activities"][0]["name"] == "웹 보안 스터디"
        assert "검증하지 않음" in context["activities_source"]
        assert "실력, 적성" in sent["instructions"]
        assert timeout == 7.0
        return Response()

    monkeypatch.setattr(survey, "urlopen", fake_urlopen)
    response = client.post("/api/ai/survey/chat", json=body, headers=headers)
    assert response.status_code == 200
    assert response.json() == {"answer": "기초부터 시작하세요."}
    body["answers"][0] = -1
    assert client.post("/api/ai/survey/chat", json=body, headers=headers).status_code == 422
    body["answers"][0] = 4
    body["activities"][0]["status"] = "보관"
    assert client.post("/api/ai/survey/chat", json=body, headers=headers).status_code == 422


class FakeResponse:
    def __init__(self, raw: bytes):
        self.raw = raw

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def read(self, *_):
        return self.raw


BODY = {
    "answers": [2] * 15,
    "messages": [{"role": "user", "content": "추천 이유가 궁금해요"}],
    "activities": [],
}


def _answer(text="답"):
    return json.dumps({"output": [{"content": [{"type": "output_text", "text": text}]}]}).encode()


def test_daily_limit_counts_only_answered_calls(client, people, monkeypatch):
    headers = login(client, "alice")
    use_settings(monkeypatch, openai_api_key="test-key", ai_daily_limit=2)
    raws = iter([b"not json", _answer(), _answer()])
    monkeypatch.setattr(survey, "urlopen", lambda request, timeout: FakeResponse(next(raws)))
    # 응답이 JSON 이 아니면 502, 이 호출은 한도에 세지 않는다.
    assert client.post("/api/ai/survey/chat", json=BODY, headers=headers).status_code == 502
    assert client.post("/api/ai/survey/chat", json=BODY, headers=headers).status_code == 200
    assert client.post("/api/ai/survey/chat", json=BODY, headers=headers).status_code == 200
    res = client.post("/api/ai/survey/chat", json=BODY, headers=headers)
    assert res.status_code == 429 and "2회" in res.json()["detail"]
    # 한도는 사람마다 따로 센다.
    monkeypatch.setattr(survey, "urlopen", lambda request, timeout: FakeResponse(_answer()))
    assert client.post("/api/ai/survey/chat", json=BODY, headers=login(client, "bob")).status_code == 200


@pytest.mark.parametrize("base", ["https://proxy.example/v1", "https://proxy.example/v1/"])
def test_custom_base_url(client, people, monkeypatch, base):
    use_settings(monkeypatch, openai_api_key="test-key", openai_base_url=base)
    seen = []

    def fake(request, timeout):
        seen.append(request.full_url)
        return FakeResponse(_answer())

    monkeypatch.setattr(survey, "urlopen", fake)
    assert client.post("/api/ai/survey/chat", json=BODY, headers=login(client, "alice")).status_code == 200
    assert seen == ["https://proxy.example/v1/responses"]


# ---------- 대화형 설문 (/survey/next) ----------

ACTIVITIES = [
    {"name": "웹 해킹 스터디", "type": "study", "field": "웹 보안", "status": "진행 중", "goal": "기초",
     "joined": False},
    {"name": "포렌식 프로젝트", "type": "project", "field": "디지털 포렌식", "status": "계획", "goal": "분석",
     "joined": True},
]


def _turns(n):
    return [{"question": f"질문 {i}", "choices": ["가", "나", "다"], "answer": "가" if i % 2 else "잘 모르겠다"}
            for i in range(n)]


def _question(text="새 질문", choices=("하나", "둘", "셋"), fields=None):
    fields = fields or survey.FIELDS
    return {"done": False, "recommendation": None, "question": {
        "text": text, "choices": [{"text": c, "field": f} for c, f in zip(choices, fields, strict=False)]}}


def _recommendation(**changes):
    rec = {
        "summary": "웹 보안부터 탐구해 보면 재미있을 것 같아요.",
        "fields": [{"name": name, "score": score, "reason": "고른 답 인용"}
                   for name, score in zip(survey.FIELDS, [90, 40, 60, 20, 30], strict=True)],
        "next_steps": ["로컬에서 실습 사이트 띄워 보기", "CTF 웹 문제 풀어 보기"],
        "activities": [{"name": "웹 해킹 스터디", "reason": "웹 보안 분야"},
                       {"name": "포렌식 프로젝트", "reason": "이미 참여 중"},
                       {"name": "없는 활동", "reason": "목록에 없음"}],
    }
    rec.update(changes)
    return {"done": True, "question": None, "recommendation": rec}


def _fake(monkeypatch, *outputs, seen=None):
    raws = iter(outputs)

    def fake(request, timeout):
        if seen is not None:
            seen.append(json.loads(request.data))
        item = next(raws)
        return FakeResponse(item if isinstance(item, bytes) else _answer(json.dumps(item, ensure_ascii=False)))

    monkeypatch.setattr(survey, "urlopen", fake)


def test_status(client, people, monkeypatch):
    assert client.get("/api/ai/status").status_code == 401
    headers = login(client, "alice")
    use_settings(monkeypatch, openai_api_key=None, ai_daily_limit=60)
    assert client.get("/api/ai/status", headers=headers).json() == {
        "enabled": False, "used": 0, "limit": 60, "minQuestions": 5, "maxQuestions": 8}
    use_settings(monkeypatch, openai_api_key="k")
    assert client.get("/api/ai/status", headers=headers).json()["enabled"] is True


def test_next_question_flow(client, people, monkeypatch):
    body = {"turns": [], "activities": ACTIVITIES}
    assert client.post("/api/ai/survey/next", json=body).status_code == 401
    headers = login(client, "alice")
    use_settings(monkeypatch, openai_api_key=None)
    assert client.post("/api/ai/survey/next", json=body, headers=headers).status_code == 503
    use_settings(monkeypatch, openai_api_key="test-key", openai_model="m")
    seen = []
    # '잘 모르겠다'·중복·공백 선택지는 빠진다. 화면에는 분야 없이 글만 보낸다.
    _fake(monkeypatch, _question(choices=(" 하나 ", "둘", "둘", "잘 모르겠다", "셋"),
                                 fields=["웹 보안", "리버싱", "리버싱", "암호학", "시스템 보안"]), seen=seen)
    res = client.post("/api/ai/survey/next", json=body, headers=headers)
    assert res.status_code == 200
    assert res.json() == {"done": False, "question": {"text": "새 질문", "choices": ["하나", "둘", "셋"]},
                          "asked": 0, "max": 8}
    sent = seen[0]
    assert sent["store"] is False and sent["model"] == "m"
    assert "대화형 설문 길잡이" in sent["instructions"]
    fmt = sent["text"]["format"]
    assert fmt["type"] == "json_schema" and fmt["strict"] is True and fmt["name"] == "survey_question"
    assert fmt["schema"]["properties"]["done"]["enum"] == [False]
    choice_schema = fmt["schema"]["properties"]["question"]["properties"]["choices"]["items"]
    assert choice_schema["properties"]["field"]["enum"] == survey.FIELDS
    context = json.loads(sent["input"][0]["content"])
    assert context["asked"] == 0 and context["activities"][1]["joined"] is True
    assert client.get("/api/ai/status", headers=headers).json()["used"] == 1


def test_next_modes_and_recommendation(client, people, monkeypatch):
    headers = login(client, "alice")
    use_settings(monkeypatch, openai_api_key="k")
    seen = []
    # 5문항부터는 AI가 끝낼지 고른다.
    _fake(monkeypatch, _recommendation(), seen=seen)
    res = client.post("/api/ai/survey/next", json={"turns": _turns(5), "activities": ACTIVITIES}, headers=headers)
    assert res.status_code == 200
    data = res.json()
    assert data["done"] is True and seen[0]["text"]["format"]["name"] == "survey_either"
    rec = data["recommendation"]
    assert [f["name"] for f in rec["fields"]] == ["웹 보안", "시스템 보안", "리버싱", "암호학", "디지털 포렌식"]
    # 이미 참여 중인 활동과 목록에 없는 활동은 빠진다. 스키마도 참여하지 않은 활동 이름만 허용한다.
    assert rec["activities"] == [{"name": "웹 해킹 스터디", "reason": "웹 보안 분야"}]
    rec_schema = seen[0]["text"]["format"]["schema"]["properties"]["recommendation"]["anyOf"][0]
    assert rec_schema["properties"]["activities"]["items"]["properties"]["name"]["enum"] == ["웹 해킹 스터디"]
    # 모델이 활동을 하나도 고르지 않으면 1·2위 분야(웹 보안·시스템 보안)와 같은 분야의 활동을 넣는다.
    _fake(monkeypatch, _recommendation(activities=[]))
    rec = client.post("/api/ai/survey/next", json={"turns": _turns(5), "activities": ACTIVITIES},
                      headers=headers).json()["recommendation"]
    assert rec["activities"] == [{"name": "웹 해킹 스터디", "reason": "추천 분야인 웹 보안 분야의 활동이에요."}]
    # 개수가 넘치면 거절하지 않고 자른다. 활동은 거른 뒤 3개까지.
    many = [{"name": f"활동 {i}", "type": "study", "field": "웹 보안", "status": "계획", "goal": "g"} for i in range(5)]
    _fake(monkeypatch, _recommendation(next_steps=[f"할 일 {i}" for i in range(6)],
                                       activities=[{"name": f"활동 {i}", "reason": "r"} for i in range(5)]))
    rec = client.post("/api/ai/survey/next", json={"turns": _turns(6), "activities": many},
                      headers=headers).json()["recommendation"]
    assert len(rec["next_steps"]) == 4 and [a["name"] for a in rec["activities"]] == ["활동 0", "활동 1", "활동 2"]
    # 8문항이면 추천만 받는다.
    _fake(monkeypatch, _recommendation(), seen=seen)
    res = client.post("/api/ai/survey/next", json={"turns": _turns(8), "activities": []}, headers=headers)
    assert res.json()["recommendation"]["activities"] == []
    assert seen[1]["text"]["format"]["name"] == "survey_recommend"
    assert client.post("/api/ai/survey/next", json={"turns": _turns(9)}, headers=headers).status_code == 422


def test_next_retries_once_then_502(client, people, monkeypatch):
    headers = login(client, "alice")
    use_settings(monkeypatch, openai_api_key="k")
    body = {"turns": _turns(2)}
    # 첫 답이 틀리면(추천 시기 아님) 한 번 더 받는다.
    _fake(monkeypatch, _recommendation(), _question())
    assert client.post("/api/ai/survey/next", json=body, headers=headers).json()["done"] is False
    bad_fields = _recommendation(fields=[{"name": "웹 보안", "score": 90, "reason": "r"}] * 5)
    for outputs in [
        (b"not json", _question()),  # 네트워크·형식 오류는 다시 시도하지 않고 바로 502
        (_question(choices=("하나", "둘")), _question(text="질문 0")),  # 선택지 부족, 앞 질문 반복
        # 선택지가 같은 분야를 가리킴(예·아니요형), 분야 이름이 목록에 없음
        (_question(choices=("네", "아니요", "가끔"), fields=["웹 보안"] * 3),
         _question(fields=["웹 보안", "리버싱", "네트워크"])),
    ]:
        _fake(monkeypatch, *outputs)
        assert client.post("/api/ai/survey/next", json=body, headers=headers).status_code == 502
    _fake(monkeypatch, bad_fields, bad_fields)
    assert client.post("/api/ai/survey/next", json={"turns": _turns(8)}, headers=headers).status_code == 502
    # 실패한 호출은 한도에 세지 않는다.
    assert client.get("/api/ai/status", headers=headers).json()["used"] == 1


def test_next_rejects_bad_turns(client, people, monkeypatch):
    headers = login(client, "alice")
    use_settings(monkeypatch, openai_api_key="k")
    for turn in [
        {"question": "q", "choices": ["가", "나"], "answer": "다"},  # 선택지에 없는 답
        {"question": "q", "choices": ["가"], "answer": "가"},  # 선택지 하나
        {"question": "q", "choices": ["가", " "], "answer": "가"},  # 빈 선택지
    ]:
        assert client.post("/api/ai/survey/next", json={"turns": [turn]}, headers=headers).status_code == 422


def test_shared_daily_limit(client, people, monkeypatch):
    headers = login(client, "alice")
    use_settings(monkeypatch, openai_api_key="k", ai_daily_limit=2)
    _fake(monkeypatch, _question(), _answer())
    assert client.post("/api/ai/survey/next", json={"turns": []}, headers=headers).status_code == 200
    assert client.post("/api/ai/survey/chat", json=BODY, headers=headers).status_code == 200
    assert client.post("/api/ai/survey/next", json={"turns": []}, headers=headers).status_code == 429
    assert client.post("/api/ai/survey/chat", json=BODY, headers=headers).status_code == 429


def test_chat_with_dynamic_result(client, people, monkeypatch):
    headers = login(client, "alice")
    use_settings(monkeypatch, openai_api_key="k")
    rec = _recommendation()["recommendation"]
    rec["activities"] = rec["activities"][:1]
    seen = []
    _fake(monkeypatch, _answer("웹 보안이 1위인 이유는..."), seen=seen)
    body = {"dialogue": _turns(5), "recommendation": rec, "activities": ACTIVITIES,
            "messages": [{"role": "user", "content": "왜 웹 보안이죠?"}]}
    res = client.post("/api/ai/survey/chat", json=body, headers=headers)
    assert res.status_code == 200 and res.json()["answer"].startswith("웹 보안")
    context = json.loads(seen[0]["input"][0]["content"])
    assert context["survey_type"] == "dynamic" and len(context["dialogue"]) == 5
    assert context["recommendation"]["fields"][0]["name"] == "웹 보안"
    assert "survey_type" in seen[0]["instructions"]
    # 설문 결과는 둘 중 하나만, 대화형은 두 값이 함께 있어야 한다.
    for broken in [
        {**body, "answers": [2] * 15},
        {k: v for k, v in body.items() if k != "recommendation"},
        {k: v for k, v in body.items() if k not in ("dialogue", "recommendation")},
    ]:
        assert client.post("/api/ai/survey/chat", json=broken, headers=headers).status_code == 422
