import { useState } from "react";
import { api } from "../api";
import {
  ALL_TERMS,
  CSV_URL,
  countWithShare,
  rowsForTerm,
  share,
  termOptions,
  thresholdError,
  type AolReport,
  type AolStats,
  type Thresholds,
} from "../aol";
import { Card, ErrorNote, Loading, PageHeader } from "../components/ui";
import { useApi } from "../hooks";

function StatCells({ s }: { s: AolStats }) {
  return (
    <>
      <td>{s.students_assessed}</td>
      <td>{s.mean_percent === null ? "n/a" : `${s.mean_percent}%`}</td>
      <td>{countWithShare(s.below_count, s.below_share)}</td>
      <td>{countWithShare(s.meets_count, s.meets_share)}</td>
      <td>{countWithShare(s.exceeds_count, s.exceeds_share)}</td>
      <td>
        <strong>{share(s.meets_or_exceeds_share)}</strong>
      </td>
    </>
  );
}

function ThresholdsCard({
  value,
  canManage,
  onSaved,
}: {
  value: Thresholds;
  canManage: boolean;
  onSaved: () => void;
}) {
  const [meets, setMeets] = useState(String(value.meets_at));
  const [exceeds, setExceeds] = useState(String(value.exceeds_at));
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const save = async () => {
    const m = Number(meets);
    const e = Number(exceeds);
    const problem = thresholdError(m, e);
    setError(problem);
    if (problem) return;
    setBusy(true);
    try {
      await api("/admin/aol/settings", {
        method: "PUT",
        body: { meets_at: m, exceeds_at: e },
      });
      onSaved();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Card title="Expectations">
      <p className="muted">
        A student meets expectations on a goal at {value.meets_at}% of the
        maximum marks of the criteria mapped to it, and exceeds them at{" "}
        {value.exceeds_at}%. Below {value.meets_at}% is below expectations.
      </p>
      {canManage && (
        <div className="aol-controls">
          <label>
            Meets at (%)
            <input
              type="number"
              min={1}
              max={100}
              value={meets}
              onChange={(e) => setMeets(e.target.value)}
            />
          </label>
          <label>
            Exceeds at (%)
            <input
              type="number"
              min={1}
              max={100}
              value={exceeds}
              onChange={(e) => setExceeds(e.target.value)}
            />
          </label>
          <button
            className="btn btn-secondary btn-sm"
            disabled={busy}
            onClick={() => void save()}
          >
            Save thresholds
          </button>
        </div>
      )}
      <ErrorNote message={error} />
    </Card>
  );
}

export default function AdminAol({ canManage }: { canManage: boolean }) {
  const { data, error, reload } = useApi<AolReport>("/admin/aol/report");
  const [term, setTerm] = useState(ALL_TERMS);
  if (error) return <ErrorNote message={error} />;
  if (!data) return <Loading />;
  const terms = termOptions(data);
  return (
    <>
      <PageHeader
        eyebrow="Institution admin"
        title="Assurance of learning"
        subtitle="Attainment of each programme learning goal, from released results only. Drafts and unreleased marks are never counted."
        actions={
          <a className="btn btn-secondary" href={CSV_URL} download>
            Download CSV
          </a>
        }
      />
      <ThresholdsCard
        key={`${data.thresholds.meets_at}-${data.thresholds.exceeds_at}`}
        value={data.thresholds}
        canManage={canManage}
        onSaved={reload}
      />
      {data.goals.length === 0 ? (
        <Card>
          <p className="muted">
            No learning goals yet.{" "}
            {canManage ? (
              <a href="#/admin/learning-goals">Add learning goals</a>
            ) : (
              "Ask an admin to add learning goals"
            )}{" "}
            and map rubric criteria to them to see evidence here.
          </p>
        </Card>
      ) : (
        <>
          {terms.length > 1 && (
            <div className="aol-controls">
              <label>
                Term
                <select value={term} onChange={(e) => setTerm(e.target.value)}>
                  <option value={ALL_TERMS}>All terms</option>
                  {terms.map((t) => (
                    <option key={t.id} value={t.id}>
                      {t.name}
                    </option>
                  ))}
                </select>
              </label>
            </div>
          )}
          <p className="fine">
            {data.results_counted} released results carry marks on mapped
            criteria. The CSV holds the same counts, with no student names.
          </p>
          {data.goals.map((goal) => {
            const rows = rowsForTerm(goal, term);
            return (
              <Card
                key={goal.id}
                title={`${goal.code} ${goal.title}`}
                action={
                  <span className="muted small">
                    {goal.mapped_criteria} mapped criteria
                  </span>
                }
              >
                {goal.description && (
                  <p className="muted">{goal.description}</p>
                )}
                {rows.length === 0 ? (
                  <p className="muted">
                    No released results on criteria mapped to this goal
                    {term === ALL_TERMS ? "" : " in this term"} yet.
                  </p>
                ) : (
                  <table className="table">
                    <thead>
                      <tr>
                        <th>Course</th>
                        <th>Term</th>
                        <th>Students assessed</th>
                        <th>Mean</th>
                        <th>Below</th>
                        <th>Meets</th>
                        <th>Exceeds</th>
                        <th>Meets or exceeds</th>
                      </tr>
                    </thead>
                    <tbody>
                      {rows.map((row) => (
                        <tr key={row.course_id}>
                          <td>
                            <strong>{row.course_code}</strong>{" "}
                            <small className="muted">{row.course_name}</small>
                          </td>
                          <td>{row.term ?? "n/a"}</td>
                          <StatCells s={row} />
                        </tr>
                      ))}
                      {term === ALL_TERMS && goal.overall && (
                        <tr>
                          <td>
                            <strong>All courses</strong>
                          </td>
                          <td />
                          <StatCells s={goal.overall} />
                        </tr>
                      )}
                    </tbody>
                  </table>
                )}
              </Card>
            );
          })}
        </>
      )}
    </>
  );
}
