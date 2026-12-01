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
import type { Assignment, Me } from "../types";

export default function StudentHome({ me }: { me: Me }) {
  const { data, error, loading } = useApi<Assignment[]>("/assignments");
  const first = me.user.display_name.split(" ")[0];
  return (
    <>
      <PageHeader
        eyebrow="Student workspace"
        title={`Hi ${first}`}
        subtitle="Your project assessments. Submit your work, complete the video viva, and see results once your faculty releases them."
      />
      <ErrorNote message={error} />
      {loading && !data ? (
        <Loading />
      ) : data?.length ? (
        <div className="assignment-list">
          {data.map((a) => {
            const s = a.my_submission;
            const next = !s
              ? "Submit your project"
              : s.status === "viva_pending" || s.status === "viva_in_progress"
                ? "Take your video viva"
                : s.status === "released"
                  ? "View result"
                  : "Waiting for faculty review";
            return (
              <a
                key={a.id}
                className="assignment-row"
                href={`#/assignments/${a.id}`}
              >
                <div className="assignment-main">
                  <div className="row-meta">
                    <Badge tone="info">{a.course?.code}</Badge>
                    <span className="muted">{a.course?.name}</span>
                  </div>
                  <h3>{a.title}</h3>
                  <div className="row-meta">
                    {s ? (
                      <StatusBadge status={s.status} />
                    ) : (
                      <Badge tone="warn">Not submitted</Badge>
                    )}
                    <span className="muted">{dueIn(a.due_at)}</span>
                    {a.viva_required && <Badge tone="accent">Video viva</Badge>}
                  </div>
                </div>
                <span className="next-step">{next} →</span>
              </a>
            );
          })}
        </div>
      ) : (
        <Card>
          <Empty title="Nothing assigned yet">
            Your faculty has not published any assessments.
          </Empty>
        </Card>
      )}
    </>
  );
}
