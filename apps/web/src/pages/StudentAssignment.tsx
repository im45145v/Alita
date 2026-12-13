import { useRef, useState, type FormEvent } from "react";
import { api } from "../api";
import AccommodationNotice from "../components/AccommodationNotice";
import {
  Badge,
  Card,
  ErrorNote,
  Loading,
  PageHeader,
  ScoreBar,
  StatusBadge,
} from "../components/ui";
import { bytes, dueIn, formatDate } from "../format";
import { useApi } from "../hooks";
import { studentRecordingNote } from "../retention";
import { navigate } from "../router";
import type { Assignment, SubmissionDetail } from "../types";
import { RubricView } from "./FacultyAssignment";

const STEPS = [
  { key: "submitted", label: "Submitted" },
  { key: "viva", label: "Video viva" },
  { key: "review", label: "Faculty review" },
  { key: "released", label: "Result released" },
];

function stepIndex(status: string | undefined): number {
  if (!status) return -1;
  if (status === "released") return 3;
  if (status === "under_review") return 2;
  if (status === "viva_pending" || status === "viva_in_progress") return 1;
  return 0;
}

export default function StudentAssignment({ id }: { id: string }) {
  const { data: a, error, reload } = useApi<Assignment>(`/assignments/${id}`);
  const subId = a?.my_submission?.id;
  const { data: sub, reload: reloadSub } = useApi<SubmissionDetail>(
    subId ? `/submissions/${subId}` : null,
  );
  const [files, setFiles] = useState<File[]>([]);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [replace, setReplace] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  if (error) return <ErrorNote message={error} />;
  if (!a) return <Loading />;
  const s = a.my_submission;
  const idx = stepIndex(s?.status);
  const open =
    a.status === "published" && (!a.due_at || new Date(a.due_at) > new Date());
  const showUpload = open && (!s || (replace && s.status !== "released"));

  const upload = async (e: FormEvent) => {
    e.preventDefault();
    if (!files.length) return;
    setBusy(true);
    setUploadError(null);
    const form = new FormData();
    files.forEach((f) => form.append("files", f));
    form.append("note", note);
    try {
      await api(`/assignments/${id}/submissions`, { form });
      setFiles([]);
      setReplace(false);
      reload();
      reloadSub();
    } catch (err) {
      setUploadError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <PageHeader
        eyebrow={
          <>
            <a href="#/">My projects</a> / {a.course?.code} {a.course?.name}
          </>
        }
        title={a.title}
        subtitle={
          <span className="row-meta">
            {s ? (
              <StatusBadge status={s.status} />
            ) : (
              <Badge tone="warn">Not submitted</Badge>
            )}
            <span>{dueIn(a.due_at)}</span>
            <span className="dot-sep">·</span>
            <span>Due {formatDate(a.due_at, true)}</span>
          </span>
        }
      />
      <ol className="stepper">
        {STEPS.filter((st) => a.viva_required || st.key !== "viva").map(
          (st) => {
            const i = STEPS.indexOf(st);
            return (
              <li
                key={st.key}
                className={i < idx ? "done" : i === idx ? "current" : ""}
              >
                <span className="step-dot">{i < idx ? "✓" : i + 1}</span>
                {st.label}
              </li>
            );
          },
        )}
      </ol>

      <div className="grid-2">
        <div className="stack">
          {sub?.result && (
            <Card title="Your result" className="result-card">
              <div className="result-head">
                <div>
                  <strong className="big">
                    {sub.result.total_marks}
                    <small>/{sub.result.max_marks}</small>
                  </strong>
                  <span className="muted">
                    Released {formatDate(sub.result.released_at, true)}
                  </span>
                </div>
                <span className="grade">{sub.result.grade}</span>
              </div>
              {sub.result.feedback && (
                <blockquote className="feedback">
                  {sub.result.feedback}
                </blockquote>
              )}
              <div className="bars">
                {sub.result.breakdown.map((b) => (
                  <div key={b.criterion} className="bar-row">
                    <span>
                      {b.criterion}
                      {b.faculty_note && (
                        <small className="block muted">{b.faculty_note}</small>
                      )}
                    </span>
                    <ScoreBar value={b.marks} max={b.max_marks} />
                    <strong>
                      {b.marks}/{b.max_marks}
                    </strong>
                  </div>
                ))}
              </div>
            </Card>
          )}

          {sub?.interview &&
            (studentRecordingNote(sub) ||
              sub.interview.media?.agreed_notice) && (
              <Card title="Your viva recordings">
                {studentRecordingNote(sub) && (
                  <p data-testid="recording-retention-note">
                    {studentRecordingNote(sub)}
                  </p>
                )}
                {sub.interview.media?.agreed_notice && (
                  <p className="muted" data-testid="agreed-notice">
                    When you consented, you were told:{" "}
                    {sub.interview.media.agreed_notice.how_long}
                  </p>
                )}
              </Card>
            )}

          {s &&
            (s.status === "viva_pending" ||
              s.status === "viva_in_progress") && (
              <Card className="cta-card">
                <h3>Your video viva is ready</h3>
                <p>
                  {a.viva_question_count} recorded questions based on your own
                  submission. You will need a camera and microphone (a quick
                  device check comes first). Answer on camera in your own words,
                  with specifics: sources, numbers, and the decisions you made.
                  Thin answers trigger follow-up questions. Your faculty watches
                  the recording alongside the transcript.
                </p>
                <AccommodationNotice accommodation={sub?.accommodation} />
                <button
                  className="btn btn-primary"
                  onClick={() => navigate(`/viva/${s.id}`)}
                >
                  {s.status === "viva_in_progress"
                    ? "Resume video viva"
                    : "Start video viva"}
                </button>
              </Card>
            )}

          {s && s.status === "under_review" && (
            <Card className="cta-card neutral">
              <h3>With your faculty</h3>
              <p>
                Your submission{a.viva_required ? " and viva are" : " is"}{" "}
                complete. Nothing more is needed from you right now.
              </p>
              <ol className="next-steps" data-testid="next-steps">
                <li>
                  Your faculty reads your report
                  {a.viva_required ? " and watches your viva recordings" : ""}.
                </li>
                <li>
                  They may ask you for a short follow-up conversation if
                  something needs clarifying. That is routine, not an
                  accusation.
                </li>
                <li>
                  Your marks and feedback appear on this page once they release
                  them. Only your faculty sets the grade.
                </li>
              </ol>
            </Card>
          )}

          {sub && (
            <Card
              title="Your submission"
              action={
                open &&
                s?.status !== "released" &&
                !replace && (
                  <button
                    className="btn btn-ghost btn-sm"
                    onClick={() => setReplace(true)}
                  >
                    Replace files
                  </button>
                )
              }
            >
              {sub.documents.map((d) => (
                <div key={d.id} className="doc">
                  <strong>{d.filename}</strong>
                  <small className="muted">
                    {bytes(d.size_bytes)} · {d.word_count} words extracted ·
                    version {sub.current_version}
                  </small>
                </div>
              ))}
              {replace && (
                <p className="alert alert-warn">
                  Replacing your files creates a new version and requires a new
                  viva. Your faculty can see earlier versions and that the viva
                  was restarted.
                </p>
              )}
            </Card>
          )}

          {showUpload && (
            <Card title={s ? "Upload a new version" : "Submit your project"}>
              <form onSubmit={upload} className="upload">
                <div
                  className={`dropzone ${files.length ? "has-files" : ""}`}
                  onClick={() => inputRef.current?.click()}
                  onDragOver={(e) => e.preventDefault()}
                  onDrop={(e) => {
                    e.preventDefault();
                    setFiles(Array.from(e.dataTransfer.files).slice(0, 5));
                  }}
                >
                  <input
                    ref={inputRef}
                    type="file"
                    multiple
                    hidden
                    accept=".pdf,.docx,.pptx,.md,.txt"
                    onChange={(e) =>
                      setFiles(Array.from(e.target.files ?? []).slice(0, 5))
                    }
                    data-testid="file-input"
                  />
                  {files.length ? (
                    files.map((f) => (
                      <span key={f.name} className="file-chip">
                        {f.name} · {bytes(f.size)}
                      </span>
                    ))
                  ) : (
                    <>
                      <strong>Drop your report or deck here</strong>
                      <span className="muted">
                        PDF, DOCX, PPTX, Markdown or text · up to 5 files
                      </span>
                    </>
                  )}
                </div>
                <label>
                  Note to faculty (optional)
                  <input
                    value={note}
                    onChange={(e) => setNote(e.target.value)}
                    maxLength={2000}
                  />
                </label>
                <ErrorNote message={uploadError} />
                <p className="fine">
                  By submitting you confirm this is your own work. Any AI-tool
                  use must be disclosed in your viva.
                </p>
                <button
                  className="btn btn-primary"
                  disabled={!files.length || busy}
                >
                  {busy ? "Uploading and analysing…" : "Submit"}
                </button>
              </form>
            </Card>
          )}
        </div>
        <div className="stack">
          <Card title="Brief">
            <p className="prose">
              {a.brief || <span className="muted">No brief provided.</span>}
            </p>
          </Card>
          {a.rubric && (
            <Card title="How you will be assessed">
              <RubricView rubric={a.rubric} />
            </Card>
          )}
        </div>
      </div>
    </>
  );
}
