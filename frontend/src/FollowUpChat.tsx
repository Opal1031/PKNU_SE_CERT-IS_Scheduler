// 설문 결과 후속 질문. 기본 15문항과 대화형 설문 결과 화면이 함께 쓴다.
// 대화는 서버·브라우저에 저장하지 않고 이 화면에만 둔다(새로고침하면 사라짐).
import { useEffect, useRef, useState } from 'react';
import { askSurvey, surveyExamples } from './api';
import type { AiActivity, SurveyContext } from './api';
import { member } from './model';
import type { Model, Session } from './model';
import { Markdown } from './ui';

/** AI에게 보낼 활동 요약: 끝나지 않은 활동만, 내가 참여 중인지 표시한다. */
export function aiActivities(m: Model, s: Session): AiActivity[] {
  return m.workspaces
    .filter(w => ['계획', '진행 중', '보류'].includes(w.status))
    .slice(0, 100)
    .map(w => ({
      name: w.name.slice(0, 100),
      type: w.type,
      field: w.field.slice(0, 30),
      status: w.status,
      goal: w.goal.slice(0, 500),
      joined: member(w, s.userId)
    }));
}

type ChatMessage = { role: 'user' | 'assistant'; content: string };

/** 결과에 관해 자유롭게 묻는 창. 예시 질문을 누르면 입력칸에 채운다. */
export default function FollowUpChat({
  context,
  activities,
  sent
}: {
  context: SurveyContext;
  activities: AiActivity[];
  /** OpenAI로 전송되는 설문 자료 설명(설문 방식마다 다름). */
  sent: string;
}) {
  const [question, setQuestion] = useState('');
  const [chat, setChat] = useState<ChatMessage[]>([]);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const [examples, setExamples] = useState<string[]>([]);
  const log = useRef<HTMLDivElement>(null);

  useEffect(() => {
    surveyExamples()
      .then(data => setExamples(data.questions))
      .catch(() => undefined);
  }, []);
  // 새 메시지가 오면 대화 맨 아래로 내린다.
  useEffect(() => {
    if (log.current) log.current.scrollTop = log.current.scrollHeight;
  }, [chat.length, loading]);

  async function ask(event: React.FormEvent) {
    event.preventDefault();
    const content = question.trim();
    if (!content || loading) return;
    // 서버는 최근 10개(사용자 질문으로 끝나게)까지만 받는다.
    const messages = [...chat, { role: 'user' as const, content }].slice(-9);
    setLoading(true);
    setError('');
    setChat(messages);
    setQuestion('');
    try {
      const { answer } = await askSurvey(context, messages, activities);
      setChat([...messages, { role: 'assistant', content: answer }]);
    } catch (e) {
      // 실패하면 보낸 질문을 입력칸으로 되돌려 다시 보낼 수 있게 한다.
      setChat(chat);
      setQuestion(content);
      setError(e instanceof Error ? e.message : '응답을 가져오지 못했어요.');
    } finally {
      setLoading(false);
    }
  }

  return (
    <section className="home-panel survey-result-card followup" aria-labelledby="followup-title">
      <h3 id="followup-title">결과에 관해 질문하기</h3>
      <p className="note-line">
        질문, {sent}, 현재 화면의 미완료 활동 이름·분야·상태·목표·참여 여부가 OpenAI API로 전송됩니다. 이름이나
        비밀번호는 입력하지 마세요.
      </p>
      {examples.length > 0 && (
        <details className="followup-examples">
          <summary>예시 질문 {examples.length}개 보기</summary>
          <div className="button-row" aria-label="예시 질문">
            {examples.map(example => (
              <button key={example} type="button" className="button quiet small" onClick={() => setQuestion(example)}>
                {example}
              </button>
            ))}
          </div>
        </details>
      )}
      {(chat.length > 0 || loading) && (
        <div className="followup-log" ref={log} role="log" aria-label="후속 질문 대화" tabIndex={0}>
          {chat.map((message, index) => (
            <article key={index} className={`followup-msg ${message.role}`}>
              <div className="message-name">{message.role === 'user' ? '나' : 'CERT-IS 길잡이'}</div>
              {message.role === 'user' ? <p>{message.content}</p> : <Markdown body={message.content} />}
            </article>
          ))}
          {loading && (
            <p className="followup-msg assistant note-line" role="status">
              답변을 만드는 중…
            </p>
          )}
        </div>
      )}
      <form className="followup-form" onSubmit={ask}>
        <label htmlFor="survey-followup" className="sr-only">
          후속 질문
        </label>
        <input
          id="survey-followup"
          value={question}
          onChange={event => setQuestion(event.target.value)}
          placeholder="예: 왜 이 분야가 1위인가요?"
          maxLength={1000}
          required
        />
        <button className="button primary" disabled={loading || !question.trim()}>
          {loading ? '생성 중…' : '보내기'}
        </button>
      </form>
      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}
    </section>
  );
}
