// 대화형 AI 설문(#10, #11). 앞선 답을 보고 AI가 다음 질문을 만들고, 충분히 물으면 분야를 추천한다.
// 질문 방식과 추천 기준은 백엔드의 app/ai/QUESTION_SKILL.md 에 있다. 진행 상태는 사용자별로 화면 설정(prefs)에 저장한다.
import { Fragment, useEffect, useRef, useState } from 'react';
import { nextSurvey } from './api';
import type { AiStatus } from './api';
import FollowUpChat, { aiActivities } from './FollowUpChat';
import { canView, name, url } from './model';
import { emptyDialogue, surveyFields, UNKNOWN_ANSWER } from './recommend';
import type { AiDialogue } from './recommend';
import { Heading, Icon } from './ui';
import type { ViewProps } from './ui';

export default function DynamicSurvey({
  model: m,
  session: s,
  prefs: p,
  setPrefs,
  open,
  status,
  onFixed
}: ViewProps & { status: AiStatus; onFixed: () => void }) {
  const dialogue = p.aiDialogues[s.userId] || emptyDialogue;
  const { turns, pending, recommendation } = dialogue;
  const [selected, setSelected] = useState<string>();
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const busy = useRef(false),
    current = useRef<HTMLElement>(null),
    result = useRef<HTMLElement>(null),
    messages = useRef<HTMLDivElement>(null);
  const max = status.maxQuestions;

  function save(next: AiDialogue) {
    setPrefs({ aiDialogues: { ...p.aiDialogues, [s.userId]: next } });
  }
  // 지금까지의 문답을 보내 다음 질문 또는 추천을 받는다. 동시에 두 번 부르지 않는다.
  async function fetchNext(list = turns) {
    if (busy.current) return;
    busy.current = true;
    setLoading(true);
    setError('');
    try {
      const res = await nextSurvey(list, aiActivities(m, s));
      save(
        res.done
          ? { turns: list, pending: null, recommendation: res.recommendation }
          : { turns: list, pending: res.question, recommendation: null }
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : 'AI 질문을 가져오지 못했어요.');
    } finally {
      busy.current = false;
      setLoading(false);
    }
  }
  // 답을 기다리는 질문도 추천도 없으면(처음 시작·답한 직후) 다음 질문을 받는다.
  useEffect(() => {
    if (!pending && !recommendation && !error) void fetchNext();
  }, [pending, recommendation, turns.length]);
  // 새 질문이 오면 그 질문(끝나면 결과)에 포커스를 주고 대화창을 맨 아래로 내린다.
  useEffect(() => {
    (recommendation ? result.current : current.current)?.focus({ preventScroll: true });
    if (messages.current) messages.current.scrollTop = messages.current.scrollHeight;
  }, [pending?.text, !!recommendation, loading]);

  function answer(event: React.FormEvent) {
    event.preventDefault();
    if (!pending || !selected || loading) return;
    setSelected(undefined);
    save({
      turns: [...turns, { question: pending.text, choices: pending.choices, answer: selected }],
      pending: null,
      recommendation: null
    });
  }
  // i번 답부터 다시: 그 질문을 다시 묻고 뒤의 문답은 지운다(뒤 질문은 앞 답을 보고 만든 것이라).
  function redo(i: number) {
    setError('');
    setSelected(turns[i].answer);
    save({ turns: turns.slice(0, i), pending: { text: turns[i].question, choices: turns[i].choices }, recommendation: null });
  }
  function restart() {
    setError('');
    setSelected(undefined);
    save(emptyDialogue);
  }

  const heading = (
    <Heading title={recommendation ? 'AI 설문 결과' : 'AI 설문'}>
      {recommendation ? (
        <>
          <button className="button quiet small" onClick={() => redo(turns.length - 1)}>
            마지막 답 수정
          </button>
          <button className="button small" onClick={restart}>
            다시 시작
          </button>
        </>
      ) : (
        <span className="tag">AI 대화형 설문</span>
      )}
      <button className="button quiet small" onClick={onFixed}>
        기본 15문항 설문으로
      </button>
    </Heading>
  );

  if (recommendation) {
    const top = recommendation.fields[0];
    const jobs = surveyFields.filter(f => recommendation.fields.some(r => r.name === f.name && r.score === top.score));
    return (
      <div className="survey-page">
        {heading}
        <section className="survey-results" ref={result} tabIndex={-1} aria-labelledby="survey-results-title">
          <h2 id="survey-results-title">{top.name}부터 탐구해 볼까요?</h2>
          <div className="survey-summary">
            <p>{recommendation.summary}</p>
            <small className="note-line">
              {turns.length}개 문답 반영 · 잘 모르겠다 {turns.filter(t => t.answer === UNKNOWN_ANSWER).length}개 제외 ·
              점수는 이번 답에서 드러난 관심의 정도예요.
            </small>
          </div>
          <div className="home-dashboard survey-result-layout">
            <section className="home-panel survey-result-card survey-field-panel" aria-labelledby="survey-fields-title">
              <h3 id="survey-fields-title">분야별 관심도</h3>
              <ol className="survey-ranking" aria-label="추천 분야 순위" tabIndex={0}>
                {recommendation.fields.map(field => {
                  const rank = recommendation.fields.findIndex(other => other.score === field.score) + 1;
                  return (
                    <li key={field.name} className={rank === 1 ? 'top' : ''}>
                      <span className="survey-rank">
                        {recommendation.fields.filter(other => other.score === field.score).length > 1 ? '공동 ' : ''}
                        {rank}위
                      </span>
                      <strong className="survey-field-name">{field.name}</strong>
                      <p>{field.reason}</p>
                      <meter min={0} max={100} value={field.score} aria-label={`${field.name} 관심도`} />
                      <strong className="survey-score">
                        {field.score}
                        <small>/100</small>
                      </strong>
                    </li>
                  );
                })}
              </ol>
            </section>
            <aside className="home-side survey-result-side" aria-label="추천 활동과 다음 할 일">
              <section className="home-panel survey-result-card" aria-labelledby="survey-activities-title">
                <h3 id="survey-activities-title">추천 스터디 / 프로젝트</h3>
                <p className="note-line">아직 참여하지 않은 활동 중 관련 있는 것만 골랐어요.</p>
                <div className="survey-activities" role="region" aria-label="추천 활동 목록" tabIndex={0}>
                  {recommendation.activities.map(pick => {
                    const w = m.workspaces.find(other => other.name === pick.name);
                    return (
                      <div key={pick.name}>
                        <span className={`workspace-initial ${w?.type || 'study'}`}>{w?.initial || pick.name[0]}</span>
                        <div>
                          <strong>{pick.name}</strong>
                          <small>{pick.reason}</small>
                        </div>
                        {w &&
                          (canView(w, s) ? (
                            <a className="button small" href={url(w)} aria-label={`${w.name} 활동 열기`} title="활동 열기">
                              <Icon name="right" />
                            </a>
                          ) : (
                            <button
                              className="button small"
                              aria-label={`${w.name} 활동 보기`}
                              title="활동 보기"
                              onClick={() => open({ kind: 'workspace-info', workspaceId: w.id })}
                            >
                              <Icon name="right" />
                            </button>
                          ))}
                      </div>
                    );
                  })}
                  {!recommendation.activities.length && (
                    <p className="note-line">지금 등록된 활동 중에는 딱 맞는 것이 없어요. 아래 할 일부터 시작해 보세요.</p>
                  )}
                </div>
              </section>
              <section className="home-panel survey-result-card" aria-labelledby="survey-steps-title">
                <h3 id="survey-steps-title">이번 주에 해볼 일</h3>
                <div className="survey-job-list" role="region" aria-label="다음 할 일" tabIndex={0}>
                  <ul className="survey-steps">
                    {recommendation.next_steps.map(step => (
                      <li key={step}>{step}</li>
                    ))}
                  </ul>
                  <div className="button-row">
                    {jobs.map(f => (
                      <span key={f.id} className="tag">
                        {f.job}
                      </span>
                    ))}
                  </div>
                </div>
              </section>
            </aside>
          </div>
          <p className="survey-disclaimer">
            답변을 바탕으로 한 관심 방향이며 실력·적성 판정이 아니에요. 다섯 분야가 보안 분야 전체를 대표하지는 않아요.
          </p>
          <FollowUpChat
            context={{ dialogue: turns, recommendation }}
            activities={aiActivities(m, s)}
            sent="이번 설문의 질문·선택지·내 답과 추천 결과"
          />
        </section>
      </div>
    );
  }

  const choice = selected && pending && (pending.choices.includes(selected) || selected === UNKNOWN_ANSWER) ? selected : undefined;
  return (
    <div className="survey-page">
      {heading}
      <div className="survey-layout">
        <section className="survey-chat" aria-label="AI 설문 대화">
          <header className="survey-header">
            <span className="survey-avatar">
              <Icon name="ai" />
            </span>
            <div>
              <strong>CERT-IS 길잡이</strong>
              <small>답을 보고 다음 질문을 골라요</small>
            </div>
            <span className="survey-count">
              질문 {Math.min(turns.length + 1, max)} · 최대 {max}
            </span>
          </header>
          <progress className="survey-progress" aria-label="설문 진행률" value={turns.length} max={max} />
          <div className="survey-messages" ref={messages} role="region" aria-label="질문 대화 내역" tabIndex={0}>
            <article className="message">
              <div className="message-name">CERT-IS 길잡이</div>
              <div className="message-text">
                <strong>어떤 보안 분야부터 탐구해 볼까요?</strong>
                <p>
                  평소 모습에 가장 가까운 답을 골라 주세요. 시험이 아니니 정답은 없어요. 고른 답을 보고 다음 질문을
                  골라서 {status.minQuestions}~{max}개 질문 뒤에 어울리는 분야와 활동을 추천해 드릴게요.
                </p>
              </div>
            </article>
            {turns.map((turn, i) => (
              <Fragment key={i}>
                <article className="message survey-question">
                  <div className="message-name">
                    CERT-IS 길잡이 <span>질문 {i + 1}</span>
                  </div>
                  <div className="message-text">
                    <h2>{turn.question}</h2>
                  </div>
                </article>
                <article className="message own">
                  <div className="message-name">
                    {name(s.userId)}
                    <button
                      className="button quiet small"
                      aria-label={`${i + 1}번 답부터 다시`}
                      title="이 답부터 다시 (뒤의 질문은 새로 만들어요)"
                      disabled={loading}
                      onClick={() => redo(i)}
                    >
                      수정
                    </button>
                  </div>
                  <div className="message-text">{turn.answer}</div>
                </article>
              </Fragment>
            ))}
            {pending && (
              <article
                ref={current}
                tabIndex={-1}
                aria-labelledby="survey-current-question"
                className="message survey-question current"
              >
                <div className="message-name">
                  CERT-IS 길잡이 <span>질문 {turns.length + 1}</span>
                </div>
                <div className="message-text">
                  <h2 id="survey-current-question">{pending.text}</h2>
                </div>
              </article>
            )}
            {loading && (
              <p className="message note-line" role="status">
                {turns.length ? '답을 보고 다음 질문을 고르는 중…' : '첫 질문을 준비하는 중…'}
              </p>
            )}
            {error && (
              <div className="message survey-error" role="alert">
                <p>{error}</p>
                <div className="button-row">
                  <button className="button small" onClick={() => void fetchNext()}>
                    다시 시도
                  </button>
                  <button className="button quiet small" onClick={onFixed}>
                    기본 15문항 설문으로
                  </button>
                </div>
              </div>
            )}
          </div>
        </section>
        <form className="survey-composer" aria-label="설문 답변" onSubmit={answer}>
          <fieldset className="survey-choices" disabled={!pending || loading}>
            <legend>{pending ? '가장 가까운 답을 골라 주세요.' : '질문을 기다리는 중이에요.'}</legend>
            {pending &&
              [...pending.choices, UNKNOWN_ANSWER].map(option => (
                <label key={option} className={`survey-choice ${option === UNKNOWN_ANSWER ? 'unknown' : ''}`}>
                  <input
                    type="radio"
                    name={`choice-${turns.length}`}
                    value={option}
                    checked={choice === option}
                    onChange={() => setSelected(option)}
                  />
                  <span>{option}</span>
                </label>
              ))}
          </fieldset>
          <div className="survey-actions">
            <button
              className="button quiet"
              type="button"
              disabled={!turns.length || loading}
              onClick={() => redo(turns.length - 1)}
            >
              <Icon name="left" />
              이전 질문
            </button>
            <button className="button primary" disabled={!choice || loading}>
              다음
              <Icon name="right" />
            </button>
          </div>
          <small className="survey-storage">
            질문·선택지·내 답과 현재 화면의 미완료 활동 요약이 OpenAI API로 전송돼요. 진행 상태는 이 브라우저에
            사용자별로 저장돼요.
          </small>
        </form>
      </div>
    </div>
  );
}
