import { Badge, Card, ErrorNote, Loading, PageHeader } from "../components/ui";
import { formatDate } from "../format";
import { useApi } from "../hooks";

interface AuditRow {
  id: string;
  occurred_at: string;
  actor: string | null;
  action: string;
  target_type: string | null;
  target_id: string | null;
  outcome: string;
  details: Record<string, unknown>;
}

export default function AdminAudit() {
  const { data, error } = useApi<AuditRow[]>("/admin/audit?limit=200");
  if (error) return <ErrorNote message={error} />;
  if (!data) return <Loading />;
  return (
    <>
      <PageHeader
        eyebrow="Institution admin"
        title="Audit trail"
        subtitle="Append-only record of sign-ins, rubric publication, submissions, viva, AI recommendations, overrides and releases. Free-text content is never logged."
      />
      <Card>
        <table className="table">
          <thead>
            <tr>
              <th>When</th>
              <th>Actor</th>
              <th>Action</th>
              <th>Target</th>
              <th>Details</th>
            </tr>
          </thead>
          <tbody>
            {data.map((r) => (
              <tr key={r.id}>
                <td className="nowrap">{formatDate(r.occurred_at, true)}</td>
                <td>{r.actor ?? <span className="muted">system</span>}</td>
                <td>
                  <Badge
                    tone={
                      r.outcome === "success"
                        ? r.action.includes("overrid")
                          ? "warn"
                          : "neutral"
                        : "bad"
                    }
                  >
                    {r.action}
                  </Badge>
                </td>
                <td className="mono small">
                  {r.target_type
                    ? `${r.target_type}:${r.target_id?.slice(0, 8)}`
                    : "—"}
                </td>
                <td className="mono small details">
                  {Object.entries(r.details)
                    .map(
                      ([k, v]) =>
                        `${k}=${typeof v === "object" ? JSON.stringify(v) : String(v)}`,
                    )
                    .join("  ")}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
    </>
  );
}
