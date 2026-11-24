"""OpenAI 호출은 가짜 응답으로 대체해 인증, 입력 검사, 출력 처리를 확인한다."""

import json

from app.api.routes import survey
from tests.support import login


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
    assert client.post("/api/ai/survey/chat", json=body, headers=headers).status_code == 503
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")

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
        context = json.loads(sent["input"][0]["content"])
        assert context["scores"] == dict.fromkeys(survey.FIELDS, 36)
        assert context["survey"][0]["answer"] == 4
        assert context["survey"][0]["weights"]["웹 보안"] == 2
        assert context["activities"][0]["name"] == "웹 보안 스터디"
        assert "검증하지 않음" in context["activities_source"]
        assert "실력, 적성" in sent["instructions"]
        assert timeout == 25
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
