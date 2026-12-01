import {
  Badge,
  Card,
  ErrorNote,
  Loading,
  PageHeader,
  RiskBadge,
  StatusBadge,
} from "../components/ui";
import { useApi } from "../hooks";
import type { Analytics, Assignment } from "../types";
import { AnalyticsView } from "./FacultyAssignment";

interface Overview {
  members: Record<string, number>;
  programmes: { name: string; code: string }[];
  assignments: (Assignment & {
    submissions: number;
    avg_ai_percent: number | null;
    avg_final_percent: number | null;
    risk: Record<string, number>;
    override_rate: number | null;
  })[];
  cohort: Analytics;
}

export default function AdminOverview() {
  const { data, error } = useApi<Overview>("/admin/overview");
  if (error) return <ErrorNote message={error} />;
  if (!data) return <Loading />;
  return (
    <>
      <PageHeader
        eyebrow="Institution admin"
        title="Assessment quality overview"
        subtitle={data.programmes.map((p) => p.name).join(" · ")}
      />
      <div className="stat-row">
        {Object.entries(data.members).map(([role, n]) => (
          <div key={role} className="stat-tile">
            <span>{role}</span>
            <strong>{n}</strong>
          </div>
        ))}
        <div className="stat-tile tone-accent">
          <span>Faculty override rate</span>
          <strong>
            {data.cohort.override_rate === null
              ? "—"
              : `${Math.round(data.cohort.override_rate * 100)}%`}
          </strong>
          <small>How often faculty change AI marks</small>
        </div>
      </div>
      <AnalyticsView data={data.cohort} />
      <Card title="Assessments across the institution">
        <table className="table">
          <thead>
            <tr>
              <th>Assessment</th>
              <th>Course</th>
              <th>Status</th>
              <th>Submissions</th>
              <th>Avg AI</th>
              <th>Avg released</th>
              <th>High risk</th>
            </tr>
          </thead>
          <tbody>
            {data.assignments.map((a) => (
              <tr key={a.id}>
                <td>
                  <a href={`#/assignments/${a.id}`}>
                    <strong>{a.title}</strong>
                  </a>
                  <small className="block muted">{a.created_by}</small>
                </td>
                <td>
                  <Badge tone="info">{a.course?.code}</Badge>
                </td>
                <td>
                  <StatusBadge status={a.status} />
                </td>
                <td>{a.submissions}</td>
                <td>
                  {a.avg_ai_percent == null ? "—" : `${a.avg_ai_percent}%`}
                </td>
                <td>
                  {a.avg_final_percent == null
                    ? "—"
                    : `${a.avg_final_percent}%`}
                </td>
                <td>
                  {a.risk.high ? (
                    <RiskBadge risk="high" />
                  ) : (
                    <span className="muted">0</span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
    </>
  );
}
