import { useEffect, useRef, useState, type FormEvent } from "react";
import { api } from "../api";
import { ErrorNote, Loading, PageHeader } from "../components/ui";
import { useApi } from "../hooks";
import { navigate } from "../router";
import type { Interview, SubmissionDetail } from "../types";

export default function Viva({ submissionId }: { submissionId: string }) {
  const { data: sub } = useApi<SubmissionDetail>(
    `/submissions/${submissionId}`,
  );
  const [interview, setInterview] = useState<Interview | null>(null);
  const [answer, setAnswer] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const endRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    api<Interview>(`/submissions/${submissionId}/interview`, { method: "POST" })
      .then(setInterview)
      .catch((err: Error) => setError(err.message));
  }, [submissionId]);

  useEffect(() => {
    endRef.current?.scrollIntoView?.({ behavior: "smooth" });
  }, [interview?.turns.length]);

  const send = async (e: FormEvent) => {
    e.preventDefault();
    if (!interview || !answer.trim()) return;
    setBusy(true);
    setError(null);
    try {
      setInterview(
        await api<Interview>(`/interviews/${interview.id}/answers`, {
          body: { content: answer },
        }),
      );
      setAnswer("");
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  if (error && !interview) return <ErrorNote message={error} />;
  if (!interview)
    return <Loading label="Preparing your viva from your submission…" />;
  const done = interview.state === "completed";
  const words = answer.trim() ? answer.trim().split(/\s+/).length : 0;

  return (
    <>
      <PageHeader
        eyebrow={
          <>
            <a href="#/">My projects</a> / {sub?.assignment.title ?? "Viva"}
          </>
        }
        title="AI viva"
        subtitle="Questions are generated from your own submission and adapt to your answers."
        actions={
          <div className="viva-progress">
            <span>
              Question{" "}
              {Math.min(interview.questions_asked, interview.max_questions)} of{" "}
              {interview.max_questions}
            </span>
            <div className="scorebar">
              <span
                className="scorebar-fill fill-accent"
                style={{
                  width: `${(100 * interview.questions_asked) / interview.max_questions}%`,
                }}
              />
            </div>
          </div>
        }
      />
      <div className="viva">
        <div className="viva-tips">
          <strong>Tips</strong>
          <ul>
            <li>
              Answer as you would to an examiner: specific, first-hand, with
              numbers.
            </li>
            <li>Name your sources, sample sizes, and assumptions.</li>
            <li>
              Vague answers get a follow-up probe. Strong answers get harder
              questions.
            </li>
            <li>
              Disclose any AI-tool use honestly; it is part of the ownership
              assessment.
            </li>
          </ul>
        </div>
        <div className="chat">
          {interview.turns.map((t) => (
            <div key={t.sequence} className={`bubble bubble-${t.speaker}`}>
              <span className="bubble-who">
                {t.speaker === "examiner" ? "Examiner" : "You"}
              </span>
              <p>{t.content}</p>
            </div>
          ))}
          <div ref={endRef} />
        </div>
        {done ? (
          <div className="viva-done">
            <strong>Viva complete.</strong> Your faculty will review your
            submission and transcript.
            <button
              className="btn btn-primary"
              onClick={() =>
                navigate(`/assignments/${sub?.assignment.id ?? ""}`)
              }
            >
              Back to assessment
            </button>
          </div>
        ) : (
          <form className="composer" onSubmit={send}>
            <textarea
              rows={4}
              value={answer}
              onChange={(e) => setAnswer(e.target.value)}
              placeholder="Type your answer…"
              disabled={busy}
              onKeyDown={(e) => {
                if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) void send(e);
              }}
            />
            <div className="composer-foot">
              <span className="muted">{words} words · Ctrl+Enter to send</span>
              <ErrorNote message={error} />
              <button
                className="btn btn-primary"
                disabled={busy || !answer.trim()}
              >
                {busy ? "Sending…" : "Send answer"}
              </button>
            </div>
          </form>
        )}
      </div>
    </>
  );
}
