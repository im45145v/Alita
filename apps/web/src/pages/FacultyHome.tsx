import {
  Badge,
  Card,
  Empty,
  ErrorNote,
  Loading,
  PageHeader,
  StatusBadge,
} from "../components/ui";
import { dueIn } from "../format";
import { useApi } from "../hooks";
import type { Assignment, Catalog, Me } from "../types";

export default function FacultyHome({ me }: { me: Me }) {
  const { data, error, loading } = useApi<Assignment[]>("/assignments");
  const { data: catalog } = useApi<Catalog>("/catalog");
  const totals = (data ?? []).reduce(
    (acc, a) => {
      acc.toReview += a.stats?.to_review ?? 0;
      acc.viva += a.stats?.viva_pending ?? 0;
      acc.submitted += a.stats?.submitted ?? 0;
      return acc;
    },
    { toReview: 0, viva: 0, submitted: 0 },
  );
  const first = me.user.display_name.split(" ").slice(-1)[0];

  return (
    <>
      <PageHeader
        eyebrow="Faculty workspace"
        title={`Good to see you, Prof. ${first}`}
        subtitle="Your project assessments, AI recommendations waiting for review, and viva progress."
        actions={
          <>
            <a className="btn btn-secondary" href="#/review">
              Review queue
            </a>
            <a className="btn btn-primary" href="#/assignments/new">
              + New assessment
            </a>
          </>
        }
      />
      <div className="stat-row">
        <a className="stat-tile tone-accent stat-link" href="#/review">
          <span>Ready for your review</span>
          <strong>{totals.toReview}</strong>
          <small>Open the review queue →</small>
        </a>
        <div className="stat-tile tone-warn">
          <span>Awaiting student viva</span>
          <strong>{totals.viva}</strong>
          <small>Document evaluated</small>
        </div>
        <div className="stat-tile">
          <span>Submissions received</span>
          <strong>{totals.submitted}</strong>
          <small>Across {data?.length ?? 0} assessments</small>
        </div>
      </div>
      <ErrorNote message={error} />
      {loading && !data ? (
        <Loading />
      ) : data && data.length ? (
        <div className="assignment-list">
          {data.map((a) => (
            <a
              key={a.id}
              className="assignment-row"
              href={`#/assignments/${a.id}`}
            >
              <div className="assignment-main">
                <div className="row-meta">
                  <Badge tone="info">{a.course?.code}</Badge>
                  <span className="muted">{a.course?.name}</span>
                  <span className="dot-sep">·</span>
                  <span className="muted">
                    {catalog?.kinds[a.kind] ?? a.kind}
                  </span>
                </div>
                <h3>{a.title}</h3>
                <div className="row-meta">
                  <StatusBadge status={a.status} />
                  <span className="muted">{dueIn(a.due_at)}</span>
                  {a.viva_required && (
                    <Badge tone="accent">
                      Video viva · {a.viva_question_count} Qs
                    </Badge>
                  )}
                </div>
              </div>
              {a.stats && (
                <div className="assignment-stats">
                  <div>
                    <strong>
                      {a.stats.submitted}/{a.stats.enrolled}
                    </strong>
                    <span>submitted</span>
                  </div>
                  <div>
                    <strong>{a.stats.viva_pending}</strong>
                    <span>viva pending</span>
                  </div>
                  <div className={a.stats.to_review ? "highlight" : ""}>
                    <strong>{a.stats.to_review}</strong>
                    <span>to review</span>
                  </div>
                  <div>
                    <strong>{a.stats.released}</strong>
                    <span>released</span>
                  </div>
                </div>
              )}
            </a>
          ))}
        </div>
      ) : (
        <Card>
          <Empty title="No assessments yet">
            Create your first project assessment from an MBA rubric template.
          </Empty>
        </Card>
      )}
    </>
  );
}
