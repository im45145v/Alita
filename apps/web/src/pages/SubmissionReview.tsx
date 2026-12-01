import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api";
import {
  AiNotice,
  Badge,
  Card,
  Empty,
  ErrorNote,
  Loading,
  PageHeader,
  RiskBadge,
  ScoreBar,
  StatusBadge,
} from "../components/ui";
import { bytes, formatDate, pct } from "../format";
import { useApi } from "../hooks";
import {
  SPEEDS,
  TURN_SIGNAL_LABEL,
  savedSpeed,
  turnSignals,
} from "../reviewSignals";
import type { Evidence, ReviewQueue, SubmissionDetail, Turn } from "../types";

type Final = { marks: number; reason: string };

const LEVEL_TONE: Record<string, "good" | "accent" | "warn" | "bad"> = {
  Exemplary: "good",
  Proficient: "accent",
  Developing: "warn",
  Beginning: "bad",
};

function EvidenceItem({
  e,
  onJump,
}: {
  e: Evidence;
  onJump: (e: Evidence) => void;
}) {
  return (
    <li className={`evidence evidence-${e.source}`}>
      <button type="button" onClick={() => onJump(e)} className="evidence-btn">
        <span className="evidence-src">
          {e.source === "viva" ? `Viva · turn ${e.turn}` : e.locator}
          {e.label && (
            <Badge
              tone={
                e.label === "strong"
                  ? "good"
                  : e.label === "thin"
                    ? "bad"
                    : "neutral"
              }
            >
              {e.label}
            </Badge>
          )}
        </span>
        <q>{e.quote}</q>
      </button>
    </li>
  );
}

const MEDIA_FLAG_LABEL: Record<string, string> = {
  no_speech_detected: "no speech detected",
  face_not_visible: "face not visible",
  no_video_track: "no video track",
  typed_fallback: "typed, not recorded",
  video_static: "picture barely changes (still image?)",
  check_code_not_heard: "check code not heard",
  long_delay_before_answer: "long gap before answering",
  transcript_from_browser: "transcript from student's browser",
};

function secs(n: number): string {
  const s = Math.max(0, Math.floor(n));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

function Playback({
  turn,
  rate = 1,
  focus = false,
}: {
  turn: Turn;
  rate?: number;
  focus?: boolean;
}) {
  const ref = useRef<HTMLVideoElement>(null);
  useEffect(() => {
    if (ref.current) ref.current.playbackRate = rate;
  }, [rate]);
  useEffect(() => {
    const v = ref.current;
    if (!focus || !v) return;
    v.currentTime = 0;
    void v.play()?.catch(() => undefined);
  }, [focus]);
  const m = turn.meta?.media;
  const url = turn.media?.recording_url;
  const sig = m?.signals;
  const segs = m?.stt?.segments ?? [];
  return (
    <div className="playback">
      {url && (
        <video
          ref={ref}
          controls
          preload="metadata"
          src={url}
          onLoadedMetadata={(e) => {
            e.currentTarget.playbackRate = rate;
          }}
          data-testid={`recording-${turn.sequence}`}
        />
      )}
      <div className="media-badges">
        {m?.mode === "video" && <Badge tone="accent">recorded on camera</Badge>}
        {m?.mode === "typed" && (
          <Badge tone="warn">
            typed fallback{m.fallback_reason ? ` · ${m.fallback_reason}` : ""}
          </Badge>
        )}
        {m?.mode === "seeded" && (
          <Badge tone="neutral">seeded demo · no recording</Badge>
        )}
        {m?.stt && (
          <Badge tone="neutral">
            STT: {m.stt.engine}
            {m.stt.model ? ` ${m.stt.model}` : ""} ({m.stt.where})
          </Badge>
        )}
        {(m?.duration_s ?? sig?.duration_s) != null && (
          <Badge tone="neutral">
            {secs((m?.duration_s ?? sig?.duration_s) as number)} long
            {m?.probe?.verified ? " · server-checked" : ""}
          </Badge>
        )}
        {m?.check_code && m.check_code_heard != null && (
          <Badge tone={m.check_code_heard ? "good" : "warn"}>
            check code {m.check_code.split("").join(" ")}{" "}
            {m.check_code_heard ? "heard" : "not heard"}
          </Badge>
        )}
        {m?.seconds_since_question != null && (
          <Badge tone="neutral">
            uploaded {secs(m.seconds_since_question)} after question shown
          </Badge>
        )}
        {sig?.speech_seconds != null && (
          <Badge tone="neutral">
            ~{Math.round(sig.speech_seconds)}s of speech
          </Badge>
        )}
        {sig?.face_checked && sig.face_visible_ratio != null && (
          <Badge tone={sig.face_visible_ratio >= 0.5 ? "good" : "warn"}>
            face visible in {Math.round(sig.face_visible_ratio * 100)}% of
            frames
          </Badge>
        )}
        {(m?.flags ?? []).map((f) => (
          <Badge key={f} tone="bad">
            {MEDIA_FLAG_LABEL[f] ?? f}
          </Badge>
        ))}
      </div>
      {segs.length > 1 && url && (
        <div className="segments" aria-label="Timed transcript">
          {segs.map((sg, i) => (
            <button
              key={i}
              type="button"
              className="segment"
              onClick={() => {
                if (ref.current) {
                  ref.current.currentTime = sg.start;
                  void ref.current.play().catch(() => undefined);
                }
              }}
            >
              <time>{secs(sg.start)}</time>
              {sg.text}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

export function TurnView({
  turn,
  rate,
  focus,
}: {
  turn: Turn;
  rate?: number;
  focus?: boolean;
}) {
  const a = turn.meta?.analysis;
  const hasMedia = turn.speaker === "student" && !!turn.meta?.media;
  const timed = (turn.meta?.media?.stt?.segments?.length ?? 0) > 1;
  return (
    <div id={`turn-${turn.sequence}`} className={`turn turn-${turn.speaker}`}>
      <div className="turn-head">
        <strong>
          {turn.speaker === "examiner" ? "ALITA examiner" : "Student"}
        </strong>
        {turn.meta?.follow_up && <Badge tone="warn">follow-up probe</Badge>}
        {turn.meta?.difficulty === "challenge" && (
          <Badge tone="accent">escalated</Badge>
        )}
        <span className="muted">#{turn.sequence}</span>
      </div>
      {hasMedia && <Playback turn={turn} rate={rate} focus={focus} />}
      {!(hasMedia && timed && turn.media?.recording_url) && (
        <p>{turn.content}</p>
      )}
      {turn.meta?.reason && turn.speaker === "examiner" && (
        <small className="muted">Why: {turn.meta.reason}</small>
      )}
      {a && (
        <div className="analysis">
          <Badge
            tone={
              a.label === "strong"
                ? "good"
                : a.label === "thin"
                  ? "bad"
                  : "neutral"
            }
          >
            {a.label}
          </Badge>
          <span>specificity {a.specificity.toFixed(2)}</span>
          <span>grounding {a.grounding.toFixed(2)}</span>
          <span>{a.word_count} words</span>
          {a.notes.map((n) => (
            <small key={n} className="note">
              {n}
            </small>
          ))}
        </div>
      )}
    </div>
  );
}

export default function SubmissionReview({
  id,
  canManage,
  query,
}: {
  id: string;
  canManage: boolean;
  query?: URLSearchParams;
}) {
  const { data, setData, error } = useApi<SubmissionDetail>(
    `/submissions/${id}`,
  );
  const [finals, setFinals] = useState<Record<string, Final>>({});
  const [panel, setPanel] = useState<"viva" | "source" | "profile">("viva");
  const [highlight, setHighlight] = useState<string | null>(null);
  const [feedback, setFeedback] = useState("");
  const [withoutViva, setWithoutViva] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [rate, setRate] = useState(savedSpeed);
  const [focusSeq, setFocusSeq] = useState<number | null>(null);
  const { data: queue } = useApi<ReviewQueue>(
    canManage ? "/review-queue" : null,
  );
  const jumped = useRef(false);

  const focusTurn = (seq: number) => {
    setPanel("viva");
    setHighlight(`turn-${seq}`);
    setFocusSeq(seq);
    setTimeout(
      () =>
        document
          .getElementById(`turn-${seq}`)
          ?.scrollIntoView({ behavior: "smooth", block: "start" }),
      50,
    );
  };

  // Deep links from the review queue: ?turn=N opens that answer's clip,
  // ?panel=source|profile opens the document side.
  useEffect(() => {
    if (!data || jumped.current || !query) return;
    jumped.current = true;
    const turn = Number(query.get("turn"));
    const p = query.get("panel");
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (turn) focusTurn(turn);
    else if (p === "source" || p === "profile") setPanel(p);
  }, [data, query]);

  useEffect(() => {
    if (!data?.evaluation) return;
    const next: Record<string, Final> = {};
    for (const r of data.evaluation.recommendations) {
      const d = data.decisions?.[r.criterion_id];
      next[r.criterion_id] = {
        marks: d ? d.final_marks : r.recommended_marks,
        reason: d?.reason ?? "",
      };
    }
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setFinals(next);
  }, [data]);

  const run = data?.evaluation;
  const finalTotal = useMemo(
    () => Object.values(finals).reduce((s, f) => s + (Number(f.marks) || 0), 0),
    [finals],
  );

  if (error) return <ErrorNote message={error} />;
  if (!data) return <Loading />;
  const order = queue?.order ?? [];
  const nextId = order.includes(id)
    ? order[order.indexOf(id) + 1]
    : order.find((x) => x !== id);
  const flagged = (data.interview?.turns ?? [])
    .map((t) => ({ seq: t.sequence, codes: turnSignals(t) }))
    .filter((t) => t.codes.length > 0);
  const changeRate = (r: number) => {
    setRate(r);
    globalThis.localStorage?.setItem("alita.playbackRate", String(r));
  };
  const stepFlag = (dir: 1 | -1) => {
    if (!flagged.length) return;
    const i = flagged.findIndex((f) => f.seq === focusSeq);
    const next =
      i < 0
        ? dir === 1
          ? 0
          : flagged.length - 1
        : (i + dir + flagged.length) % flagged.length;
    focusTurn(flagged[next].seq);
  };
  const released = Boolean(data.result);
  const editable = canManage && !released && Boolean(run);

  const jump = (e: Evidence) => {
    if (e.source === "viva") {
      setPanel("viva");
      setTimeout(
        () =>
          document
            .getElementById(`turn-${e.turn}`)
            ?.scrollIntoView({ behavior: "smooth", block: "center" }),
        50,
      );
      setHighlight(`turn-${e.turn}`);
    } else if (e.chunk_id) {
      setPanel("source");
      setHighlight(e.chunk_id);
      setTimeout(
        () =>
          document
            .getElementById(`chunk-${e.chunk_id}`)
            ?.scrollIntoView({ behavior: "smooth", block: "center" }),
        50,
      );
    }
  };

  const act = async (label: string, fn: () => Promise<SubmissionDetail>) => {
    setBusy(label);
    setActionError(null);
    setSaved(false);
    try {
      setData(await fn());
      if (label === "save") setSaved(true);
    } catch (err) {
      setActionError((err as Error).message);
    } finally {
      setBusy(null);
    }
  };

  const decisionsBody = () => ({
    decisions: Object.entries(finals).map(([criterion_id, f]) => ({
      criterion_id,
      final_marks: Number(f.marks),
      reason: f.reason,
    })),
  });

  const overrides = run
    ? run.recommendations.filter(
        (r) =>
          finals[r.criterion_id] &&
          Number(finals[r.criterion_id].marks) !== r.recommended_marks,
      ).length
    : 0;
  const missingReasons = run
    ? run.recommendations.filter((r) => {
        const f = finals[r.criterion_id];
        return (
          f &&
          Number(f.marks) !== r.recommended_marks &&
          f.reason.trim().length < 5
        );
      }).length
    : 0;
  const vivaDone = Boolean(run?.with_viva);

  return (
    <>
      <PageHeader
        eyebrow={
          <>
            <a href="#/">Assessments</a> /{" "}
            <a href={`#/assignments/${data.assignment.id}`}>
              {data.assignment.title}
            </a>
          </>
        }
        title={data.student.name}
        subtitle={
          <span className="row-meta">
            <StatusBadge status={data.status} />
            <span>Version {data.current_version}</span>
            <span className="dot-sep">·</span>
            <span>Updated {formatDate(data.updated_at, true)}</span>
          </span>
        }
        actions={
          <>
            {canManage && (
              <a className="btn btn-ghost" href="#/review">
                ← Queue
              </a>
            )}
            {canManage && nextId && (
              <a
                className="btn btn-secondary"
                href={`#/submissions/${nextId}`}
                data-testid="next-in-queue"
              >
                Next in queue →
              </a>
            )}
            {editable && (
              <button
                className="btn btn-secondary"
                disabled={Boolean(busy)}
                onClick={() =>
                  act("rerun", () =>
                    api(`/submissions/${id}/evaluate`, { method: "POST" }),
                  )
                }
              >
                {busy === "rerun" ? "Re-evaluating…" : "Re-run AI evaluation"}
              </button>
            )}
          </>
        }
      />
      <AiNotice label={data.engine?.label} />
      <ErrorNote message={actionError} />

      {run ? (
        <div className="summary-strip">
          <div>
            <span className="muted">AI recommendation</span>
            <strong className="big">
              {run.total_recommended}
              <small>/{run.max_total}</small>
            </strong>
            <span className="muted">
              {pct(run.total_recommended, run.max_total)}% ·{" "}
              {run.with_viva ? "report + viva" : "report only"}
            </span>
          </div>
          <div>
            <span className="muted">
              {released ? "Released result" : "Your proposed result"}
            </span>
            <strong className="big accent">
              {released ? data.result?.total_marks : finalTotal}
              <small>/{run.max_total}</small>
            </strong>
            <span className="muted">
              {released
                ? `Grade ${data.result?.grade}`
                : `${overrides} override${overrides === 1 ? "" : "s"}`}
            </span>
          </div>
          <div className="summary-integrity">
            <span className="muted">Integrity signals</span>
            <RiskBadge risk={run.integrity.risk} />
            <ul>
              {run.integrity.flags.length ? (
                run.integrity.flags.map((f) => (
                  <li key={f.code} className={`flag flag-${f.severity}`}>
                    {f.message}
                  </li>
                ))
              ) : (
                <li className="flag flag-low">No integrity signals raised.</li>
              )}
            </ul>
            <small className="muted">{run.integrity.disclaimer}</small>
          </div>
        </div>
      ) : (
        <Card>
          <Empty title="No evaluation yet" />
        </Card>
      )}

      <div className="review-layout">
        <div className="review-main">
          {run?.recommendations.map((r) => {
            const f = finals[r.criterion_id] ?? {
              marks: r.recommended_marks,
              reason: "",
            };
            const changed = Number(f.marks) !== r.recommended_marks;
            return (
              <section
                key={r.id}
                className={`criterion-card ${changed ? "changed" : ""}`}
              >
                <header>
                  <div>
                    <h3>{r.criterion_name}</h3>
                    <div className="row-meta">
                      <Badge tone={LEVEL_TONE[r.level] ?? "neutral"}>
                        {r.level}
                      </Badge>
                      <Badge
                        tone={
                          r.confidence === "high"
                            ? "good"
                            : r.confidence === "low"
                              ? "warn"
                              : "neutral"
                        }
                      >
                        {r.confidence} confidence
                      </Badge>
                      {r.evidence_source !== "document" && (
                        <Badge tone="accent">viva-weighted</Badge>
                      )}
                    </div>
                  </div>
                  <div className="criterion-score">
                    <span className="muted">AI</span>
                    <strong>
                      {r.recommended_marks}
                      <small>/{r.max_marks}</small>
                    </strong>
                  </div>
                </header>
                <ScoreBar value={r.recommended_marks} max={r.max_marks} />
                <p className="rationale">{r.rationale}</p>
                {r.evidence.length > 0 ? (
                  <ul className="evidence-list">
                    {r.evidence.map((e, i) => (
                      <EvidenceItem key={i} e={e} onJump={jump} />
                    ))}
                  </ul>
                ) : (
                  <p className="muted small">
                    No supporting evidence found — treat this score with
                    caution.
                  </p>
                )}
                <div className="decision">
                  <label>
                    Final marks
                    <input
                      type="number"
                      step={0.5}
                      min={0}
                      max={r.max_marks}
                      value={f.marks}
                      disabled={!editable}
                      onChange={(e) =>
                        setFinals((s) => ({
                          ...s,
                          [r.criterion_id]: {
                            ...f,
                            marks: Number(e.target.value),
                          },
                        }))
                      }
                    />
                  </label>
                  <label className="grow">
                    {changed
                      ? "Reason for override (required, audited)"
                      : "Note to student (optional)"}
                    <input
                      value={f.reason}
                      disabled={!editable}
                      placeholder={
                        changed
                          ? "e.g. Sensitivity analysis is in Appendix B, which the AI missed"
                          : ""
                      }
                      onChange={(e) =>
                        setFinals((s) => ({
                          ...s,
                          [r.criterion_id]: { ...f, reason: e.target.value },
                        }))
                      }
                    />
                  </label>
                </div>
                {data.decisions?.[r.criterion_id] && (
                  <small className="muted">
                    Last decision by {data.decisions[r.criterion_id].reviewer} ·{" "}
                    {formatDate(
                      data.decisions[r.criterion_id].created_at,
                      true,
                    )}
                  </small>
                )}
              </section>
            );
          })}

          {editable && run && (
            <Card title="Decide and release" className="release-card">
              <p className="muted">
                Save your decisions at any time. Releasing publishes the
                official marks and your feedback to the student; the AI
                recommendation itself is never shown to them.
              </p>
              <label>
                Feedback to student
                <textarea
                  rows={4}
                  value={feedback}
                  onChange={(e) => setFeedback(e.target.value)}
                  placeholder="Strengths, what to improve, and how the viva informed the grade…"
                />
              </label>
              {!vivaDone && data.assignment.viva_required && (
                <label className="checkbox warn">
                  <input
                    type="checkbox"
                    checked={withoutViva}
                    onChange={(e) => setWithoutViva(e.target.checked)}
                  />
                  The student has not completed the viva. Release anyway
                  (recorded in the audit trail).
                </label>
              )}
              {missingReasons > 0 && (
                <div className="alert alert-warn">
                  Add a reason for {missingReasons} overridden criteri
                  {missingReasons === 1 ? "on" : "a"}.
                </div>
              )}
              {saved && (
                <div className="alert alert-good">Decisions saved.</div>
              )}
              <div className="form-actions">
                <button
                  className="btn btn-secondary"
                  disabled={Boolean(busy) || missingReasons > 0}
                  onClick={() =>
                    act("save", () =>
                      api(`/submissions/${id}/decisions`, {
                        body: decisionsBody(),
                      }),
                    )
                  }
                >
                  {busy === "save" ? "Saving…" : "Save decisions"}
                </button>
                <button
                  className="btn btn-primary"
                  disabled={
                    Boolean(busy) ||
                    missingReasons > 0 ||
                    (!vivaDone && data.assignment.viva_required && !withoutViva)
                  }
                  onClick={() =>
                    act("release", async () => {
                      await api(`/submissions/${id}/decisions`, {
                        body: decisionsBody(),
                      });
                      return api(`/submissions/${id}/release`, {
                        body: { feedback, allow_without_viva: withoutViva },
                      });
                    })
                  }
                >
                  {busy === "release"
                    ? "Releasing…"
                    : `Release result (${finalTotal}/${run.max_total})`}
                </button>
              </div>
            </Card>
          )}
          {released && data.result && (
            <Card title={`Released · Grade ${data.result.grade}`}>
              <p>
                {data.result.total_marks}/{data.result.max_marks} released{" "}
                {formatDate(data.result.released_at, true)}.
              </p>
              {data.result.feedback && (
                <p className="prose">{data.result.feedback}</p>
              )}
              {canManage && (
                <p>
                  {nextId ? (
                    <a
                      className="btn btn-primary"
                      href={`#/submissions/${nextId}`}
                    >
                      Next in queue →
                    </a>
                  ) : (
                    <a className="btn btn-secondary" href="#/review">
                      Queue is clear. Back to review queue
                    </a>
                  )}
                </p>
              )}
            </Card>
          )}
        </div>

        <aside className="review-side">
          <div className="tabs" role="tablist">
            {(["viva", "source", "profile"] as const).map((t) => (
              <button
                key={t}
                role="tab"
                aria-selected={panel === t}
                className={panel === t ? "active" : ""}
                onClick={() => setPanel(t)}
              >
                {t === "viva"
                  ? "Video viva"
                  : t === "source"
                    ? "Submission"
                    : "Project profile"}
              </button>
            ))}
          </div>
          <div className="side-scroll">
            {panel === "viva" &&
              (data.interview ? (
                <>
                  {data.interview.summary &&
                    Number(data.interview.summary.answers) > 0 && (
                      <div className="viva-summary">
                        <span>
                          Avg specificity{" "}
                          <strong>
                            {String(data.interview.summary.avg_specificity)}
                          </strong>
                        </span>
                        <span>
                          Thin answers{" "}
                          <strong>
                            {String(data.interview.summary.thin_answers)}
                          </strong>
                        </span>
                        <span>
                          On camera{" "}
                          <strong>
                            {String(data.interview.summary.video_answers ?? 0)}/
                            {String(data.interview.summary.answers)}
                          </strong>
                        </span>
                        <span>
                          Ownership signal{" "}
                          <strong>
                            {String(data.interview.summary.ownership_signal)}
                          </strong>
                        </span>
                      </div>
                    )}
                  {data.interview.media?.last_device_check && (
                    <small className="muted device-line">
                      Device check:{" "}
                      {data.interview.media.last_device_check.camera_label ||
                        "camera"}{" "}
                      ·{" "}
                      {data.interview.media.last_device_check
                        .microphone_label || "microphone"}
                      {data.interview.media.last_device_check.resolution
                        ? ` · ${data.interview.media.last_device_check.resolution}`
                        : ""}{" "}
                      · consent recorded{" "}
                      {formatDate(data.interview.media.consented_at ?? "")}
                    </small>
                  )}
                  <div className="flag-nav" data-testid="flag-nav">
                    <div className="flag-nav-row">
                      <strong>
                        {flagged.length
                          ? `Flagged answers · ${flagged.length}`
                          : "No answer-level signals"}
                      </strong>
                      {flagged.length > 0 && (
                        <span className="flag-step">
                          <button
                            type="button"
                            className="btn btn-ghost btn-sm"
                            onClick={() => stepFlag(-1)}
                          >
                            ‹ Prev
                          </button>
                          <button
                            type="button"
                            className="btn btn-ghost btn-sm"
                            onClick={() => stepFlag(1)}
                          >
                            Next flag ›
                          </button>
                        </span>
                      )}
                    </div>
                    {flagged.length > 0 && (
                      <div className="flag-chips">
                        {flagged.map((f) => (
                          <button
                            key={f.seq}
                            type="button"
                            className={`flag-chip ${focusSeq === f.seq ? "active" : ""}`}
                            onClick={() => focusTurn(f.seq)}
                          >
                            #{f.seq} ·{" "}
                            {f.codes
                              .map((c) => TURN_SIGNAL_LABEL[c])
                              .join(", ")}
                          </button>
                        ))}
                      </div>
                    )}
                    <div
                      className="speed"
                      role="group"
                      aria-label="Playback speed"
                    >
                      <span className="muted">Playback speed</span>
                      {SPEEDS.map((sp) => (
                        <button
                          key={sp}
                          type="button"
                          aria-pressed={rate === sp}
                          className={rate === sp ? "active" : ""}
                          onClick={() => changeRate(sp)}
                        >
                          {sp}×
                        </button>
                      ))}
                    </div>
                  </div>
                  {data.interview.turns.map((t) => (
                    <div
                      key={t.sequence}
                      className={highlight === `turn-${t.sequence}` ? "hl" : ""}
                    >
                      <TurnView
                        turn={t}
                        rate={rate}
                        focus={focusSeq === t.sequence}
                      />
                    </div>
                  ))}
                </>
              ) : (
                <Empty title="Viva not started">
                  The student has not started the video viva yet.
                </Empty>
              ))}
            {panel === "source" && (
              <>
                <div className="doc-list">
                  {data.documents.map((d) => (
                    <div key={d.id} className="doc">
                      <strong>{d.filename}</strong>
                      <small className="muted">
                        {bytes(d.size_bytes)} · {d.word_count} words · sha256{" "}
                        {d.sha256.slice(0, 10)}…
                      </small>
                    </div>
                  ))}
                </div>
                {data.chunks?.map((c) => (
                  <div
                    key={c.id}
                    id={`chunk-${c.id}`}
                    className={`chunk ${highlight === c.id ? "hl" : ""}`}
                  >
                    <span className="chunk-loc">{c.locator}</span>
                    <p>{c.text}</p>
                  </div>
                ))}
              </>
            )}
            {panel === "profile" && data.profile && (
              <div className="profile">
                <h4>{data.profile.title}</h4>
                <p>{data.profile.summary}</p>
                <dl>
                  <dt>Length</dt>
                  <dd>{data.profile.word_count} words</dd>
                  <dt>Primary research</dt>
                  <dd>
                    {data.profile.primary_research ? "Yes" : "Not evident"}
                  </dd>
                  <dt>Frameworks</dt>
                  <dd>
                    {data.profile.frameworks.map((f) => f.name).join(", ") ||
                      "None detected"}
                  </dd>
                  <dt>Methods</dt>
                  <dd>
                    {data.profile.methods.map((m) => m.name).join(", ") ||
                      "None detected"}
                  </dd>
                </dl>
                <h5>Key quantified claims (viva anchors)</h5>
                <ul>
                  {data.profile.quantitative_claims.map((q, i) => (
                    <li key={i}>
                      <small className="muted">{q.locator}</small> {q.quote}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
          {data.history && data.history.length > 1 && (
            <div className="history">
              <strong>Evaluation history</strong>
              {data.history.map((h) => (
                <small key={h.id}>
                  {formatDate(h.created_at, true)} · {h.total}/{h.max} ·{" "}
                  {h.with_viva ? "with viva" : "report only"} · {h.model}
                </small>
              ))}
            </div>
          )}
        </aside>
      </div>
    </>
  );
}
