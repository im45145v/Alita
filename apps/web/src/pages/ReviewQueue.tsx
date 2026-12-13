import {
  Badge,
  Card,
  Empty,
  ErrorNote,
  Loading,
  PageHeader,
  StatusBadge,
} from "../components/ui";
import { useState } from "react";
import { formatDate } from "../format";
import { useApi } from "../hooks";
import {
  type QueueSort,
  queuePath,
  reasonLink,
  saveQueueSort,
  savedQueueSort,
  vivaFlagTitle,
} from "../reviewSignals";
import type { QueueRow, ReviewQueue as Queue } from "../types";

const TONE = { high: "bad", medium: "warn", low: "neutral" } as const;

function Row({ row }: { row: QueueRow }) {
  return (
    <div className="queue-row" data-testid="queue-row">
      <div className="queue-main">
        <div className="row-meta">
          <strong>{row.student}</strong>
          <span className="muted">{row.assignment.title}</span>
          <StatusBadge status={row.status} />
        </div>
        {row.reasons.length > 0 ? (
          <div className="queue-reasons">
            {row.reasons.map((r) => (
              <a
                key={r.code}
                href={`#${reasonLink(row.submission_id, r)}`}
                title={r.message}
                className="reason-link"
              >
                <Badge tone={TONE[r.severity]}>
                  {r.label}
                  {r.turns.length > 0 && ` · answer #${r.turns.join(", #")}`}
                  {r.target === "report" && " · report"}
                </Badge>
              </a>
            ))}
          </div>
        ) : (
          <small className="muted">No signals raised.</small>
        )}
      </div>
      <div className="queue-side">
        {row.with_viva && row.viva_flags != null && (
          <span
            className="viva-flag-count"
            title={vivaFlagTitle(row)}
            data-testid="viva-flags"
          >
            <Badge tone={row.viva_flags > 0 ? "warn" : "neutral"}>
              {row.viva_flags === 0
                ? "No viva flags"
                : `${row.viva_flags} viva ${row.viva_flags === 1 ? "flag" : "flags"}`}
            </Badge>
          </span>
        )}
        {row.ai_total != null && (
          <span className="muted">
            AI {row.ai_total}/{row.max_total}
            {row.with_viva ? " · with viva" : " · report only"}
          </span>
        )}
        <small className="muted">
          Updated {formatDate(row.updated_at, true)}
        </small>
        <a
          className="btn btn-secondary btn-sm"
          href={`#/submissions/${row.submission_id}`}
        >
          Review →
        </a>
      </div>
    </div>
  );
}

export default function ReviewQueue({
  assignmentId,
}: {
  assignmentId?: string | null;
}) {
  const [sort, setSort] = useState<QueueSort>(savedQueueSort);
  const { data, error, loading } = useApi<Queue>(queuePath(assignmentId, sort));
  if (error) return <ErrorNote message={error} />;
  if (loading && !data) return <Loading label="Building your review queue…" />;
  if (!data) return null;
  const first = data.order[0];
  const changeSort = (next: QueueSort) => {
    saveQueueSort(next);
    setSort(next);
  };
  const byId = new Map(
    [...data.needs_look, ...data.ready].map((r) => [r.submission_id, r]),
  );
  const flaggedFirst = data.order
    .map((sid) => byId.get(sid))
    .filter((r): r is QueueRow => Boolean(r));
  return (
    <>
      <PageHeader
        eyebrow="Faculty workspace"
        title="Review queue"
        subtitle={`${
          sort === "viva_flags"
            ? "Submissions with the most answer-level viva signals first."
            : "Submissions ordered by measured signals, strongest first."
        } A signal is a reason to watch the clip or read the passage, not a finding. You decide every grade.`}
        actions={
          first && (
            <a className="btn btn-primary" href={`#/submissions/${first}`}>
              Start reviewing →
            </a>
          )
        }
      />
      <div className="queue-sort">
        <label htmlFor="queue-sort">Order</label>
        <select
          id="queue-sort"
          value={sort}
          onChange={(e) => changeSort(e.target.value as QueueSort)}
        >
          <option value="priority">Strongest signals first</option>
          <option value="viva_flags">Most viva flags first</option>
        </select>
      </div>
      {sort === "viva_flags" ? (
        <Card title={`Most viva flags first · ${flaggedFirst.length}`}>
          {flaggedFirst.length ? (
            flaggedFirst.map((r) => <Row key={r.submission_id} row={r} />)
          ) : (
            <Empty title="Nothing to review">
              Evaluated submissions will appear here.
            </Empty>
          )}
        </Card>
      ) : (
        <>
          <Card title={`Needs a look · ${data.needs_look.length}`}>
            {data.needs_look.length ? (
              data.needs_look.map((r) => <Row key={r.submission_id} row={r} />)
            ) : (
              <Empty title="Nothing flagged">
                No submission has a medium or high signal right now.
              </Empty>
            )}
          </Card>
          <Card title={`Ready to decide · ${data.ready.length}`}>
            {data.ready.length ? (
              data.ready.map((r) => <Row key={r.submission_id} row={r} />)
            ) : (
              <Empty title="Nothing else waiting">
                Evaluated submissions without signals will appear here.
              </Empty>
            )}
          </Card>
        </>
      )}
      <details className="queue-waiting">
        <summary>
          Waiting on the student · {data.waiting_on_student.length}
          <small className="muted"> (submitted, viva not finished yet)</small>
        </summary>
        {data.waiting_on_student.length ? (
          data.waiting_on_student.map((r) => (
            <Row key={r.submission_id} row={r} />
          ))
        ) : (
          <p className="muted">No one is mid-way.</p>
        )}
      </details>
    </>
  );
}
