import {
  Badge,
  Card,
  ErrorNote,
  Loading,
  PageHeader,
  RiskBadge,
  StatusBadge,
} from "../components/ui";
import { useState } from "react";
import { api } from "../api";
import { useApi } from "../hooks";
import type { Analytics, Assignment } from "../types";
import { RecordingRetention } from "./AdminRetention";
import { AnalyticsView } from "./FacultyAssignment";

interface Overview {
  members: Record<string, number>;
  programmes: { name: string; code: string }[];
  assignments: (Assignment & {
    submissions: number;
    avg_ai_percent: number | null;
    ai_withheld: boolean;
    avg_final_percent: number | null;
    risk: Record<string, number>;
    override_rate: number | null;
  })[];
  cohort: Analytics;
}

interface Member {
  id: string;
  name: string;
  email: string;
  role: string;
  recent_failed_logins: number;
}

/** Accounts with recent failed sign-ins. Blocks expire on their own after 15
 * minutes; unlocking clears them now, e.g. after someone sprayed guesses at a
 * student's known email. */
export function SignInProblems() {
  const { data, setData } = useApi<Member[]>("/admin/members");
  const [msg, setMsg] = useState<string | null>(null);
  const flagged = (data ?? []).filter((m) => m.recent_failed_logins > 0);
  const unlock = async (m: Member) => {
    const res = await api<{ cleared_failures: number }>(
      `/admin/members/${m.id}/unlock-login`,
      { method: "POST" },
    );
    setMsg(`Cleared ${res.cleared_failures} failed sign-ins for ${m.name}.`);
    setData(
      (data ?? []).map((x) =>
        x.id === m.id ? { ...x, recent_failed_logins: 0 } : x,
      ),
    );
  };
  return (
    <Card title="Sign-in problems">
      {msg && <div className="alert alert-good">{msg}</div>}
      {flagged.length ? (
        <table className="table">
          <thead>
            <tr>
              <th>Member</th>
              <th>Role</th>
              <th>Failed sign-ins (15 min)</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {flagged.map((m) => (
              <tr key={m.id}>
                <td>
                  {m.name} <small className="muted">{m.email}</small>
                </td>
                <td>{m.role}</td>
                <td>{m.recent_failed_logins}</td>
                <td>
                  <button
                    className="btn btn-secondary btn-sm"
                    onClick={() => void unlock(m)}
                  >
                    Unlock sign-in
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <p className="muted">
          No recent failed sign-ins. Temporary blocks clear on their own after
          15 minutes, and a member can always sign in from a network they used
          before.
        </p>
      )}
    </Card>
  );
}

export default function AdminOverview({
  canManage = false,
}: {
  canManage?: boolean;
}) {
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
                  {a.ai_withheld
                    ? "Hidden until your blind marks are in"
                    : a.avg_ai_percent == null
                      ? "—"
                      : `${a.avg_ai_percent}%`}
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
      <SignInProblems />
      <RecordingRetention canManage={canManage} />
    </>
  );
}
