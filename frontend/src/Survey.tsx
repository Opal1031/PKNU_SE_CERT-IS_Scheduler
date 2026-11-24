// AI 설문 화면. 15개 문항을 대화 형식으로 하나씩 묻고, 응답 점수로 보안 분야 순위와
// 추천 활동·직무를 보여 준다. 응답은 사용자별로 화면 설정(prefs)에 저장한다.
import { Fragment, useEffect, useRef, useState } from 'react';
import { askSurvey, surveyExamples } from './api';
import { canView, name, url } from './model';
import { answerLabels, rankSurvey, surveyQuestions } from './recommend';
import type { SurveyAnswer } from './recommend';
import { Heading, Icon } from './ui';
import type { ViewProps } from './ui';

/** AI 설문 페이지. 진행 중에는 질문 대화와 답변 입력을, 모두 답하면 추천 결과를 보여 준다. */
export default function Survey({ model: m, session: s, prefs: p, setPrefs, open }: ViewProps) {
  // 진행 상태: 저장된 응답 수만큼 진행한 것으로 보고 이어 시작한다.
  // selected는 현재 문항에서 새로 고른 답이며, 없으면 저장된 답을 선택값으로 쓴다.
  const answers = p.aiSurveys[s.userId] || [];
  const [step, setStep] = useState(answers.length),
    [selected, setSelected] = useState<SurveyAnswer | undefined>(undefined);
  const [question, setQuestion] = useState('');
  const [chat, setChat] = useState<{ role: 'user' | 'assistant'; content: string }[]>([]);
  const [chatError, setChatError] = useState('');
  const [loading, setLoading] = useState(false);
  const [examples, setExamples] = useState<string[]>([]);
  const current = useRef<HTMLElement>(null),
    result = useRef<HTMLElement>(null),
    messages = useRef<HTMLDivElement>(null);
  const done = step === surveyQuestions.length,
    choice = selected === undefined ? answers[step] : selected;

  // 완료 시 분야 순위를 계산하고, 점수가 있는 1위 분야(공동 포함)를 추천 분야로 삼는다.
  const ranking = done ? rankSurvey(answers) : [],
    recommended = ranking.filter(field => field.rank === 1 && field.score > 0);
  // 추천 활동: 완료·보관이 아닌 활동 중 점수가 있는 분야의 활동을 분야 순위대로 정렬
  // ponytail: 활동·설문 분류가 달라 이름이 같은 분야만 연결하며, 분류 정책 확정 시 통합한다.
  const activities = m.workspaces
    .filter(
      w => !['완료', '보관'].includes(w.status) && ranking.some(field => field.name === w.field && field.score > 0)
    )
    .sort(
      (a, b) =>
        ranking.find(field => field.name === a.field)!.rank - ranking.find(field => field.name === b.field)!.rank
    );

  // 문항이 바뀌면 현재 질문(완료 시 결과 영역)에 포커스를 주고 대화창을 맨 아래로 내린다.
  useEffect(() => {
    (done ? result.current : current.current)?.focus({ preventScroll: true });
    if (messages.current) messages.current.scrollTop = messages.current.scrollHeight;
  }, [step]);
  useEffect(() => {
    if (done && !examples.length) surveyExamples().then(data => setExamples(data.questions)).catch(() => undefined);
  }, [done, examples.length]);

  // 문항 이동, 답변 제출(현재 문항 응답 저장 후 다음 문항), 응답을 비우고 처음부터 다시 시작
  function move(index: number) {
    setStep(index);
    setSelected(undefined);
  }
  function submit(event: React.FormEvent) {
    event.preventDefault();
    if (choice === undefined) return;
    const next = [...answers];
    next[step] = choice;
    setPrefs({ aiSurveys: { ...p.aiSurveys, [s.userId]: next } });
    setChat([]);
    move(step + 1);
  }
  function restart() {
    setPrefs({ aiSurveys: { ...p.aiSurveys, [s.userId]: [] } });
    setChat([]);
    move(0);
  }
  async function ask(event: React.FormEvent) {
    event.preventDefault();
    const content = question.trim();
    if (!content || loading) return;
    const messages = [...chat, { role: 'user' as const, content }].slice(-9);
    setLoading(true);
    setChatError('');
    try {
      const openActivities = m.workspaces
        .filter(activity => ['계획', '진행 중', '보류'].includes(activity.status))
        .slice(0, 100)
        .map(({ name, type, field, status, goal }) => ({
          name: name.slice(0, 100), type, field: field.slice(0, 30), status, goal: goal.slice(0, 500)
        }));
      const { answer } = await askSurvey(answers, messages, openActivities);
      setChat([...messages, { role: 'assistant', content: answer }]);
      setQuestion('');
    } catch (error) {
      setChatError(error instanceof Error ? error.message : '응답을 가져오지 못했어요.');
    } finally {
      setLoading(false);
    }
  }
  return (
    <div className="survey-page">
      {/* 제목 영역. 완료 후에는 답변 수정·다시 시작 버튼 표시 */}
      <Heading title={done ? 'AI 설문 결과' : 'AI 설문'}>
        {done ? (
          <>
            <button className="button quiet small" onClick={() => move(surveyQuestions.length - 1)}>
              답변 수정하기
            </button>
            <button className="button small" onClick={restart}>
              다시 시작
            </button>
          </>
        ) : (
          <span className="tag">나의 탐구 스타일 찾기</span>
        )}
      </Heading>
      {/* 설문 진행 화면: 질문 대화 영역과 답변 입력 폼 */}
      {!done && (
        <div className="survey-layout">
          <section className="survey-chat" aria-label="AI 설문 대화">
            {/* 길잡이 정보, 문항 번호, 진행률 */}
            <header className="survey-header">
              <span className="survey-avatar">
                <Icon name="ai" />
              </span>
              <div>
                <strong>CERT-IS 길잡이</strong>
                <small>일상 속 취향으로 찾아보는 공부 방향</small>
              </div>
              <span className="survey-count">
                {Math.min(step + 1, surveyQuestions.length)} / {surveyQuestions.length}
              </span>
            </header>
            <progress
              className="survey-progress"
              aria-label="설문 진행률"
              value={done ? surveyQuestions.length : step}
              max={surveyQuestions.length}
            />
            {/* 대화 내역: 인사말, 지금까지의 질문과 내 답변(답변별 수정 버튼) */}
            <div className="survey-messages" ref={messages} role="region" aria-label="질문 대화 내역" tabIndex={0}>
              <article className="message">
                <div className="message-name">CERT-IS 길잡이</div>
                <div className="message-text">
                  <strong>나와 맞는 탐구 스타일은?</strong>
                  <p>
                    안녕하세요! 평소의 나와 얼마나 비슷한지 골라 주세요. 잘하는지를 평가하는 시험이 아니므로 정답을 찾을
                    필요는 없어요. 경험이 없다면 해보고 싶은 정도로 답해 주세요.
                  </p>
                  <p>15개의 이야기를 나누고, 어울리는 분야와 활동을 함께 찾아볼게요.</p>
                </div>
              </article>
              {surveyQuestions.slice(0, done ? step : step + 1).map((question, i) => (
                <Fragment key={i}>
                  <article
                    ref={i === step ? current : undefined}
                    tabIndex={i === step ? -1 : undefined}
                    aria-labelledby={`survey-question-${i}`}
                    className={`message survey-question ${i === step ? 'current' : ''}`}
                  >
                    <div className="message-name">
                      CERT-IS 길잡이 <span>질문 {i + 1}</span>
                    </div>
                    <div className="message-text">
                      <p className="survey-prompt">
                        {
                          [
                            '먼저, 이런 모습은 어떤가요?',
                            '이번에는 이 이야기에 답해 주세요.',
                            '평소의 나를 떠올려 볼까요?'
                          ][i % 3]
                        }
                      </p>
                      <h2 id={`survey-question-${i}`}>{question.text}</h2>
                    </div>
                  </article>
                  {i < step && (
                    <article className="message own">
                      <div className="message-name">
                        {name(s.userId)}
                        <button
                          className="button quiet small"
                          aria-label={`${i + 1}번 답변 수정`}
                          onClick={() => move(i)}
                        >
                          수정
                        </button>
                      </div>
                      <div className="message-text">
                        {answers[i] === null ? '잘 모르겠다' : answerLabels[answers[i]!]}
                      </div>
                    </article>
                  )}
                </Fragment>
              ))}
            </div>
          </section>
          {/* 답변 입력: 5단계 척도와 '잘 모르겠다', 이전·다음 질문 버튼 */}
          <form className="survey-composer" aria-label="설문 답변" onSubmit={submit}>
            <fieldset className="survey-scale">
              <legend>평소의 나와 얼마나 비슷한가요?</legend>
              <div className="survey-circles">
                {answerLabels.map((label, i) => (
                  <label className={`survey-option option-${i}`} key={label} title={label}>
                    <input
                      type="radio"
                      name={`answer-${step}`}
                      value={i}
                      aria-label={label}
                      checked={choice === i}
                      onChange={() => setSelected(i)}
                    />
                    <span className="survey-circle" aria-hidden="true">
                      {choice === i && <span>✓</span>}
                    </span>
                    <span className="survey-option-label">{label}</span>
                  </label>
                ))}
              </div>
              <div className="survey-scale-ends">
                <span>전혀 그렇지 않다</span>
                <span>매우 그렇다</span>
              </div>
              <p className="survey-selection" role="status">
                {choice === undefined
                  ? '가장 가까운 동그라미를 골라 주세요.'
                  : choice === null
                    ? '잘 모르겠다'
                    : answerLabels[choice]}
              </p>
              <label className="survey-unknown">
                <input
                  type="radio"
                  name={`answer-${step}`}
                  checked={choice === null}
                  onChange={() => setSelected(null)}
                />
                잘 모르겠다
              </label>
            </fieldset>
            <div className="survey-actions">
              <button className="button quiet" type="button" disabled={step === 0} onClick={() => move(step - 1)}>
                <Icon name="left" />
                이전 질문
              </button>
              <button className="button primary" disabled={choice === undefined}>
                {step === surveyQuestions.length - 1 ? '추천 결과 보기' : '다음 질문'}
                <Icon name="right" />
              </button>
            </div>
            <small className="survey-storage">응답은 이 브라우저에 사용자별로 저장돼요.</small>
          </form>
        </div>
      )}
      {/* 설문 결과: 분야 순위, 추천 활동, 추천 직무 */}
      {done && (
        <section className="survey-results" ref={result} tabIndex={-1} aria-labelledby="survey-results-title">
          <h2 id="survey-results-title">
            {recommended.length ? '이런 분야부터 탐구해 볼까요?' : '아직 취향이 뚜렷하지 않아요.'}
          </h2>
          <p className="note-line">
            {answers.filter(answer => answer !== null).length}개 응답 반영 · 잘 모르겠다{' '}
            {answers.filter(answer => answer === null).length}개 제외 · 같은 점수는 공동 순위예요.
          </p>
          {ranking.length ? (
            <div className="home-dashboard survey-result-layout">
              {/* 분야별 점수와 순위. 같은 점수는 공동 순위로 표시 */}
              <section
                className="home-panel survey-result-card survey-field-panel"
                aria-labelledby="survey-fields-title"
              >
                <h3 id="survey-fields-title">추천 분야</h3>
                <ol className="survey-ranking" aria-label="추천 분야 순위" tabIndex={0}>
                  {ranking.map(field => (
                    <li key={field.id} className={field.rank === 1 && field.score > 0 ? 'top' : ''}>
                      <span className="survey-rank">
                        {ranking.filter(other => other.score === field.score).length > 1 ? '공동 ' : ''}
                        {field.rank}위
                      </span>
                      <strong className="survey-field-name">{field.name}</strong>
                      <p>{field.description}</p>
                      <meter min={0} max={36} value={field.score} aria-label={`${field.name} 응답 점수`} />
                      <strong className="survey-score">
                        {field.score}
                        <small>점</small>
                      </strong>
                    </li>
                  ))}
                </ol>
              </section>
              <aside className="home-side survey-result-side" aria-label="추천 활동과 직무">
                {/* 추천 활동: 열람 가능한 활동은 바로 열고, 아니면 활동 상세 창을 띄움 */}
                <section className="home-panel survey-result-card" aria-labelledby="survey-activities-title">
                  <h3 id="survey-activities-title">추천 스터디 / 프로젝트</h3>
                  <p className="note-line">등록된 활동을 분야 순위대로 모았어요.</p>
                  <div className="survey-activities" role="region" aria-label="추천 활동 목록" tabIndex={0}>
                    {activities.map(w => (
                      <div key={w.id}>
                        <span className={`workspace-initial ${w.type}`}>{w.initial}</span>
                        <div>
                          <strong>{w.name}</strong>
                          <small>
                            {w.type === 'study' ? '스터디' : '프로젝트'} · {w.field}
                          </small>
                        </div>
                        {canView(w, s) ? (
                          <a
                            className="button small"
                            href={url(w)}
                            aria-label={`${w.name} 활동 열기`}
                            title="활동 열기"
                          >
                            <span className="survey-activity-action">활동 열기</span>
                            <Icon name="right" />
                          </a>
                        ) : (
                          <button
                            className="button small"
                            aria-label={`${w.name} 활동 보기`}
                            title="활동 보기"
                            onClick={() => open({ kind: 'workspace-info', workspaceId: w.id })}
                          >
                            <span className="survey-activity-action">활동 보기</span>
                            <Icon name="right" />
                          </button>
                        )}
                      </div>
                    ))}
                    {!activities.length && <p className="note-line">현재 응답에 맞는 등록된 활동이 없어요.</p>}
                  </div>
                </section>
                {/* 추천 직무: 추천 분야(1위)에 연결된 직무 */}
                <section className="home-panel survey-result-card" aria-labelledby="survey-jobs-title">
                  <h3 id="survey-jobs-title">추천 직무</h3>
                  <p className="note-line">최고 순위 분야에 연결한 직무예요.</p>
                  <div className="survey-job-list" role="region" aria-label="추천 직무 목록" tabIndex={0}>
                    <div className="button-row">
                      {recommended.map(field => (
                        <span key={field.id} className="tag">
                          {field.job}
                        </span>
                      ))}
                    </div>
                    {!recommended.length && (
                      <p className="note-line">긍정 응답이 없어 특정 직무를 추천하기 어려워요.</p>
                    )}
                  </div>
                </section>
              </aside>
            </div>
          ) : (
            <p className="home-panel survey-no-results">
              모든 질문에 ‘잘 모르겠다’로 답해 계산할 응답이 없어요. 관심이 가는 질문부터 답변을 수정해 주세요.
            </p>
          )}
          <p className="survey-disclaimer">
            응답 기반 관심 방향이며 실력·적성 판정이 아니에요. 다섯 분야가 보안 분야 전체를 대표하지는 않아요.
          </p>
          {ranking.length > 0 && (
            <section className="home-panel survey-result-card" aria-label="설문 결과 후속 질문">
              <h3>결과에 관해 질문하기</h3>
              <p className="note-line">질문, 설문 문항·선택 답변·가중치, 현재 화면의 미완료 활동 이름·분야·상태·목표가 OpenAI API로 전송됩니다. 이름이나 비밀번호는 입력하지 마세요.</p>
              {examples.length > 0 && <details>
                <summary>예시 질문 {examples.length}개 보기</summary>
                <div className="button-row" aria-label="예시 질문">
                  {examples.map(example => <button key={example} type="button" className="button quiet small" onClick={() => setQuestion(example)}>{example}</button>)}
                </div>
              </details>}
              {chat.map((message, index) => <p key={index}><strong>{message.role === 'user' ? '나' : 'AI'}:</strong> {message.content}</p>)}
              <form onSubmit={ask}>
                <label htmlFor="survey-followup">후속 질문</label>
                <input id="survey-followup" value={question} onChange={event => setQuestion(event.target.value)} maxLength={1000} required />
                <button className="button" disabled={loading}>{loading ? '답변 생성 중…' : '질문 보내기'}</button>
              </form>
              {chatError && <p role="alert">{chatError}</p>}
            </section>
          )}
        </section>
      )}
    </div>
  );
}
