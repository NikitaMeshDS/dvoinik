import { useEffect, useState, type FormEvent } from "react";
import { Check, ShieldCheck } from "lucide-react";
import { api, message } from "./api";
import { Brand, Button, Notice } from "./components";

type Participant = {
  status: "assigned" | "completed";
  variant: string;
  text: string;
  question: string;
  terms: string;
  decision?: 0 | 1;
};
type PublicSurvey = {
  title: string;
  status: "open" | "closed";
  segments: { id: string; name: string }[];
  ask_digital_skill: boolean;
  digital_skills: { id: string; name: string }[];
  participant: Participant | null;
};

export default function RespondentSurvey({ token }: { token: string }) {
  const [survey, setSurvey] = useState<PublicSurvey | null>(null);
  const [segment, setSegment] = useState("");
  const [skill, setSkill] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    let alive = true;
    api
      .request<PublicSurvey>("/public/surveys/" + token)
      .then((value) => {
        if (alive) setSurvey(value);
      })
      .catch((e) => {
        if (alive) setError(message(e));
      });
    return () => {
      alive = false;
    };
  }, [token]);
  const start = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const result = await api.request<{ participant: Participant }>(
        `/public/surveys/${token}/start`,
        "POST",
        { segment, digital_skill: skill || null },
      );
      setSurvey((value) =>
        value ? { ...value, participant: result.participant } : value,
      );
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  };
  const answer = async (decision: 0 | 1) => {
    setBusy(true);
    setError("");
    try {
      const result = await api.request<{ participant: Participant }>(
        `/public/surveys/${token}/answer`,
        "POST",
        { decision },
      );
      setSurvey((value) =>
        value ? { ...value, participant: result.participant } : value,
      );
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  };
  const participant = survey?.participant;
  return (
    <main className="respondent-page">
      <header className="respondent-header">
        <Brand />
        <span>Короткое исследование · без регистрации</span>
      </header>
      <section className="respondent-card" aria-busy={!survey && !error}>
        {!survey && !error && <p role="status">Открываем анкету…</p>}
        {survey && participant?.status === "completed" ? (
          <div className="respondent-complete" role="status">
            <Check size={32} aria-hidden="true" />
            <h1>Спасибо, ответ сохранён</h1>
            <p>
              Больше ничего не нужно. Вы видели только один вариант; изменить
              отправленный ответ через эту ссылку нельзя.
            </p>
          </div>
        ) : survey && participant ? (
          <>
            <span className="mini-label">{survey.title}</span>
            <h1>Оцените одно предложение</h1>
            <p className="respondent-intro">
              Прочитайте условия и ответьте на вопрос. Правильных или
              неправильных ответов нет.
            </p>
            <article className="respondent-offer">
              <h2>Условия предложения</h2>
              <p>{participant.text}</p>
              {participant.terms && (
                <p className="respondent-terms">{participant.terms}</p>
              )}
            </article>
            <h2 className="respondent-question">{participant.question}</h2>
            <div className="respondent-answers">
              <Button kind="primary" disabled={busy} onClick={() => answer(1)}>
                Да
              </Button>
              <Button disabled={busy} onClick={() => answer(0)}>
                Нет
              </Button>
            </div>
          </>
        ) : survey ? (
          <>
            <span className="mini-label">Перед началом</span>
            <h1>{survey.title}</h1>
            {survey.status === "closed" ? (
              <Notice>
                Набор завершён. Новые ответы по этой ссылке не принимаются.
              </Notice>
            ) : (
              <form onSubmit={start} className="respondent-form">
                <p>
                  Выберите группу по критериям, которые сообщил исследователь.
                  После этого мы случайно покажем одно предложение.
                </p>
                <label className="field">
                  <span>Ваша группа</span>
                  <select
                    required
                    value={segment}
                    onChange={(e) => setSegment(e.target.value)}
                  >
                    <option value="">Выберите группу</option>
                    {survey.segments.map((item) => (
                      <option key={item.id} value={item.id}>
                        {item.name}
                      </option>
                    ))}
                  </select>
                </label>
                {survey.ask_digital_skill && segment === "senior" && (
                  <label className="field">
                    <span>
                      Как вы пользуетесь мобильным банком? (необязательно)
                    </span>
                    <select
                      value={skill}
                      onChange={(e) => setSkill(e.target.value)}
                    >
                      <option value="">Не хочу отвечать</option>
                      {survey.digital_skills.map((item) => (
                        <option key={item.id} value={item.id}>
                          {item.name}
                        </option>
                      ))}
                    </select>
                  </label>
                )}
                <label className="respondent-consent">
                  <input
                    type="checkbox"
                    checked={confirmed}
                    onChange={(e) => setConfirmed(e.target.checked)}
                  />
                  <span>
                    Я участвую добровольно и понимаю, что это исследовательская
                    анкета, а не оформление банковского продукта.
                  </span>
                </label>
                <Button
                  kind="primary"
                  type="submit"
                  disabled={busy || !segment || !confirmed}
                >
                  {busy ? "Готовим предложение…" : "Перейти к предложению"}
                </Button>
              </form>
            )}
          </>
        ) : null}
        {error && <Notice kind="error">{error}</Notice>}
      </section>
      <footer className="respondent-privacy">
        <ShieldCheck size={19} aria-hidden="true" />
        <p>
          Не указывайте имя, телефон, номер счёта или другие персональные
          данные. Анкета сохраняет только выбранную группу, цифровой навык (если
          задан), назначенный вариант и ответ «да» или «нет».
        </p>
      </footer>
    </main>
  );
}
