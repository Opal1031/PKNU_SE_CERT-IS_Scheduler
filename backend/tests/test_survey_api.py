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
        assert context["survey"][0]["answer"] == 4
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
