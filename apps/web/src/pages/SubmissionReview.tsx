import { useEffect, useMemo, useRef, useState } from "react";
import { staffSummary } from "../accommodations";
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
import VivaReviewPanel from "../components/VivaReviewPanel";
import { queuePath, savedQueueSort } from "../reviewSignals";
import { agreedSummary } from "../retention";
import type { Evidence, ReviewQueue, SubmissionDetail } from "../types";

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
  const [focus, setFocus] = useState<{ seq: number; nonce: number } | null>(
    null,
  );
  const { data: queue } = useApi<ReviewQueue>(
    canManage ? queuePath(null, savedQueueSort()) : null,
  );
  const jumped = useRef(false);

  // The viva panel opens the answer, scrolls to it and starts its clip.
  const focusTurn = (seq: number) => {
    setPanel("viva");
    setFocus((f) => ({ seq, nonce: (f?.nonce ?? 0) + 1 }));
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
  const released = Boolean(data.result);
  const editable = canManage && !released && Boolean(run);

  const jump = (e: Evidence) => {
    if (e.source === "viva" && e.turn != null) {
      focusTurn(e.turn);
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
            {(run.integrity.notes ?? []).length > 0 && (
              <ul data-testid="integrity-notes">
                {(run.integrity.notes ?? []).map((n) => (
                  <li key={n.code} className="flag flag-note">
                    {n.message}
                  </li>
                ))}
              </ul>
            )}
            {data.accommodation?.active && (
              <small data-testid="accommodation-summary">
                Accommodation for this student now:{" "}
                {staffSummary(data.accommodation)}.
                {data.accommodation.note
                  ? ` Staff note: ${data.accommodation.note}`
                  : ""}
              </small>
            )}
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
                      {data.interview.media.agreed_notice &&
                        ` · agreed to: recordings ${agreedSummary(
                          data.interview.media.agreed_notice,
                        )}`}
                    </small>
                  )}
                  <VivaReviewPanel
                    key={data.interview.id}
                    interview={data.interview}
                    focus={focus}
                  />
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
