import {
  Badge,
  Card,
  Empty,
  ErrorNote,
  Loading,
  PageHeader,
  StatusBadge,
} from "../components/ui";
import { formatDate } from "../format";
import { useApi } from "../hooks";
import { reasonLink } from "../reviewSignals";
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
  const path = assignmentId
    ? `/review-queue?assignment_id=${assignmentId}`
    : "/review-queue";
  const { data, error, loading } = useApi<Queue>(path);
  if (error) return <ErrorNote message={error} />;
  if (loading && !data) return <Loading label="Building your review queue…" />;
  if (!data) return null;
  const first = data.order[0];
  return (
    <>
      <PageHeader
        eyebrow="Faculty workspace"
        title="Review queue"
        subtitle="Submissions ordered by measured signals, strongest first. A signal is a reason to watch the clip or read the passage, not a finding. You decide every grade."
        actions={
          first && (
            <a className="btn btn-primary" href={`#/submissions/${first}`}>
              Start reviewing →
            </a>
          )
        }
      />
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
