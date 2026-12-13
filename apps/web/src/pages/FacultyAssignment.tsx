import { useState } from "react";
import { api } from "../api";
import CalibrationSetCard from "../components/CalibrationSetCard";
import AccommodationsPanel from "../components/AccommodationsPanel";
import {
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
import { dueIn, formatDate } from "../format";
import { useApi } from "../hooks";
import type { Analytics, Assignment, Rubric, RosterRow } from "../types";

export function RubricView({ rubric }: { rubric: Rubric }) {
  return (
    <div className="rubric">
      <div className="rubric-meta">
        <Badge tone={rubric.status === "published" ? "good" : "neutral"}>
          v{rubric.version} · {rubric.status}
        </Badge>
        {rubric.content_hash && (
          <span
            className="mono muted"
            title="SHA-256 of the published rubric content"
          >
            #{rubric.content_hash.slice(0, 12)}
          </span>
        )}
        <span className="muted">{rubric.total_marks} marks</span>
      </div>
      {rubric.criteria.map((c) => (
        <details key={c.id ?? c.name} className="rubric-row">
          <summary>
            <span className="rubric-name">
              {c.name}
              {c.evidence_source !== "document" && (
                <Badge tone="accent">
                  {c.evidence_source === "viva" ? "viva" : "report + viva"}
                </Badge>
              )}
            </span>
            <strong>{c.max_marks}</strong>
          </summary>
          {c.learning_goals && c.learning_goals.length > 0 && (
            <p className="flag-chips" aria-label="Learning goals">
              {c.learning_goals.map((g) => (
                <span key={g.id} title={g.title}>
                  <Badge tone="info">{g.code}</Badge>
                </span>
              ))}
              <small className="muted">
                Programme learning goals this criterion evidences
              </small>
            </p>
          )}
          <p>{c.description}</p>
          {Object.keys(c.descriptors).length > 0 && (
            <dl className="descriptors">
              {Object.entries(c.descriptors).map(([band, text]) => (
                <div key={band}>
                  <dt>{band}</dt>
                  <dd>{text}</dd>
                </div>
              ))}
            </dl>
          )}
        </details>
      ))}
    </div>
  );
}

export function AnalyticsView({ data }: { data: Analytics }) {
  const maxBucket = Math.max(1, ...data.distribution.map((d) => d.count));
  return (
    <div className="grid-2">
      <Card title="Cohort performance by criterion (AI recommendation)">
        {data.ai_withheld ? (
          <div className="alert alert-info" role="note">
            {data.ai_withheld_reason} Calibration items left to mark:{" "}
            {data.to_mark}.
          </div>
        ) : data.criteria.length ? (
          <div className="bars">
            {data.criteria.map((c) => (
              <div key={c.name} className="bar-row">
                <span>{c.name}</span>
                <ScoreBar value={c.avg_percent ?? 0} max={100} />
                <strong>
                  {c.avg_percent == null ? "—" : `${c.avg_percent}%`}
                </strong>
              </div>
            ))}
          </div>
        ) : (
          <Empty title="No evaluations yet" />
        )}
      </Card>
      <Card title="Distribution & integrity">
        {data.ai_withheld && (
          <p className="muted">
            The AI score distribution is hidden for the same reason.
          </p>
        )}
        <div className="histogram">
          {data.distribution.map((d) => (
            <div key={d.label} className="hist-col">
              <span
                className="hist-bar"
                style={{ height: `${(100 * d.count) / maxBucket}%` }}
              >
                {d.count > 0 && <em>{d.count}</em>}
              </span>
              <small>{d.label}</small>
            </div>
          ))}
        </div>
        <div className="kv">
          <span>Average AI recommendation</span>
          <strong>
            {data.ai_withheld
              ? "Hidden"
              : data.avg_ai_percent == null
                ? "—"
                : `${data.avg_ai_percent}%`}
          </strong>
          <span>Average released result</span>
          <strong>
            {data.avg_final_percent == null
              ? "—"
              : `${data.avg_final_percent}%`}
          </strong>
          <span>Faculty override rate</span>
          <strong>
            {data.override_rate === null
              ? "—"
              : `${Math.round(data.override_rate * 100)}%`}
          </strong>
          <span>Integrity risk</span>
          <strong>
            {["high", "medium", "low"].map((r) => (
              <span key={r} className="inline-gap">
                <RiskBadge risk={r} /> {data.risk[r] ?? 0}
              </span>
            ))}
          </strong>
        </div>
      </Card>
    </div>
  );
}

export default function FacultyAssignment({
  id,
  canManage,
  canAccommodate = false,
}: {
  id: string;
  canManage: boolean;
  canAccommodate?: boolean;
}) {
  const { data: a, error, reload } = useApi<Assignment>(`/assignments/${id}`);
  const { data: roster } = useApi<RosterRow[]>(
    `/assignments/${id}/submissions`,
  );
  const [tab, setTab] = useState<
    "submissions" | "rubric" | "analytics" | "accommodations"
  >("submissions");
  // Fetched only when the tab is opened: once your blind marks are in,
  // seeing the AI's cohort figures makes them final.
  const { data: analytics } = useApi<Analytics>(
    tab === "analytics" ? `/assignments/${id}/analytics` : null,
  );
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  if (error) return <ErrorNote message={error} />;
  if (!a) return <Loading />;

  const publish = async () => {
    setBusy(true);
    setActionError(null);
    try {
      await api(`/assignments/${id}/publish`, { method: "POST" });
      reload();
    } catch (err) {
      setActionError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const rubric = a.draft_rubric ?? a.rubric;
  return (
    <>
      <PageHeader
        eyebrow={
          <>
            <a href="#/">Assessments</a> / {a.course?.code} {a.course?.name}
          </>
        }
        title={a.title}
        subtitle={
          <span className="row-meta">
            <StatusBadge status={a.status} />
            <span>{dueIn(a.due_at)}</span>
            <span className="dot-sep">·</span>
            <span>Due {formatDate(a.due_at, true)}</span>
            {a.viva_required && (
              <Badge tone="accent">
                Video viva · {a.viva_question_count} questions
              </Badge>
            )}
          </span>
        }
        actions={
          canManage && (
            <>
              {a.status !== "draft" && (
                <a
                  className="btn btn-secondary"
                  href={`#/review?assignment=${a.id}`}
                >
                  Review queue
                </a>
              )}
              {(a.status === "draft" || a.draft_rubric) && (
                <button
                  className="btn btn-primary"
                  onClick={publish}
                  disabled={busy}
                >
                  {a.status === "draft"
                    ? "Publish to students"
                    : "Publish rubric v" + a.draft_rubric?.version}
                </button>
              )}
            </>
          )
        }
      />
      <ErrorNote message={actionError} />
      <div className="tabs" role="tablist">
        {(
          [
            "submissions",
            "rubric",
            "analytics",
            ...(canAccommodate && a.course?.id
              ? (["accommodations"] as const)
              : []),
          ] as const
        ).map((t) => (
          <button
            key={t}
            role="tab"
            aria-selected={tab === t}
            className={tab === t ? "active" : ""}
            onClick={() => setTab(t)}
          >
            {t === "submissions"
              ? `Submissions (${roster?.filter((r) => r.submission).length ?? 0})`
              : t[0].toUpperCase() + t.slice(1)}
          </button>
        ))}
      </div>
      {tab === "submissions" && (
        <Card>
          {!roster ? (
            <Loading />
          ) : (
            <table className="table">
              <thead>
                <tr>
                  <th>Student</th>
                  <th>Status</th>
                  <th>AI recommendation</th>
                  <th>Integrity</th>
                  <th>Viva</th>
                  <th>Released</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {roster.map((r) => (
                  <tr key={r.student.id}>
                    <td>
                      <strong>{r.student.name}</strong>
                      <small className="block muted">{r.student.email}</small>
                    </td>
                    <td>
                      {r.submission ? (
                        <StatusBadge status={r.submission.status} />
                      ) : (
                        <span className="muted">Not submitted</span>
                      )}
                    </td>
                    <td className="score-cell">
                      {r.ai_total != null && r.max_total ? (
                        <>
                          <span>
                            {r.ai_total}/{r.max_total}
                          </span>
                          <ScoreBar value={r.ai_total} max={r.max_total} />
                        </>
                      ) : (
                        <span className="muted">—</span>
                      )}
                    </td>
                    <td>
                      {r.submission ? (
                        <RiskBadge risk={r.risk} />
                      ) : (
                        <span className="muted">—</span>
                      )}
                    </td>
                    <td>
                      {r.submission ? (
                        r.with_viva ? (
                          <Badge tone="good">Completed</Badge>
                        ) : (
                          <Badge tone="warn">Pending</Badge>
                        )
                      ) : (
                        <span className="muted">—</span>
                      )}
                    </td>
                    <td>
                      {r.grade ? (
                        <strong>
                          {r.final_total} · {r.grade}
                        </strong>
                      ) : (
                        <span className="muted">—</span>
                      )}
                    </td>
                    <td className="right">
                      {r.submission && (
                        <a
                          className="btn btn-secondary btn-sm"
                          href={`#/submissions/${r.submission.id}`}
                        >
                          {r.submission.status === "under_review"
                            ? "Review"
                            : "Open"}
                        </a>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
      )}
      {tab === "rubric" && (
        <div className="grid-2">
          <Card title="Rubric">
            {rubric ? (
              <RubricView rubric={rubric} />
            ) : (
              <Empty title="No rubric" />
            )}
          </Card>
          <Card title="Brief">
            <p className="prose">
              {a.brief || <span className="muted">No brief provided.</span>}
            </p>
          </Card>
        </div>
      )}
      {tab === "analytics" &&
        (analytics ? <AnalyticsView data={analytics} /> : <Loading />)}
      {tab === "analytics" && canManage && a.status !== "draft" && (
        <CalibrationSetCard assignmentId={a.id} />
      )}
      {tab === "accommodations" && a.course?.id && (
        <AccommodationsPanel courseId={a.course.id} />
      )}
    </>
  );
}
