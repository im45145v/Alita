import { useState } from "react";
import {
  agreementQuery,
  agreementReading,
  bucketsText,
  kappaLabel,
  leanText,
  percent,
  type AgreementMetrics,
  type AgreementReport,
} from "../agreement";
import { Card, Empty, ErrorNote, Loading, PageHeader } from "../components/ui";
import { useApi } from "../hooks";

function MetricCells({ m }: { m: AgreementMetrics }) {
  return (
    <>
      <td>{m.decisions}</td>
      <td>{percent(m.within_10_rate)}</td>
      <td>{percent(m.exact_rate)}</td>
      <td>
        {m.mean_abs_diff === null
          ? "n/a"
          : `${m.mean_abs_diff} (${m.mean_abs_diff_percent}%)`}
      </td>
      <td>{leanText(m)}</td>
      <td>{percent(m.override_rate)}</td>
      <td>{m.kappa === null ? "n/a" : m.kappa.toFixed(2)}</td>
    </>
  );
}

const METRIC_HEADS = [
  "Decisions",
  "Within 10%",
  "Exact",
  "Mean difference (% of max)",
  "Lean",
  "Override rate",
  "Kappa",
];

export default function AiAgreement() {
  const [assignment, setAssignment] = useState("");
  const [engine, setEngine] = useState("");
  const qs = agreementQuery({ assignment, engine });
  const { data, error, loading } = useApi<AgreementReport>(
    `/analytics/agreement${qs}`,
  );
  if (error) return <ErrorNote message={error} />;
  if (loading && !data)
    return <Loading label="Comparing AI and faculty marks…" />;
  if (!data) return null;
  const o = data.overall;
  const reading = agreementReading(data);
  return (
    <>
      <PageHeader
        eyebrow={
          data.scope === "institution"
            ? "Institution admin"
            : "Faculty workspace"
        }
        title="AI agreement"
        subtitle="How closely the AI's recommended marks match the marks faculty confirmed or chose. The LLM scoring path ships only once its agreement with faculty beats the offline evaluator's."
        actions={
          <a
            className="btn btn-secondary"
            href={`/api/v1/analytics/agreement.csv${qs}`}
            download="ai-agreement.csv"
          >
            Download CSV
          </a>
        }
      />
      <div className="agreement-filters">
        <label>
          Assessment
          <select
            value={assignment}
            onChange={(e) => setAssignment(e.target.value)}
          >
            <option value="">
              {data.scope === "institution"
                ? "All assessments in the institution"
                : "All my assessments"}
            </option>
            {data.assignments.map((a) => (
              <option key={a.id} value={a.id}>
                {a.course_code ? `${a.course_code} · ` : ""}
                {a.title}
              </option>
            ))}
          </select>
        </label>
        <label>
          AI engine
          <select value={engine} onChange={(e) => setEngine(e.target.value)}>
            <option value="">All engines</option>
            {data.engines.map((en) => (
              <option
                key={`${en.provider}\n${en.model}`}
                value={`${en.provider}\n${en.model}`}
              >
                {en.label} ({en.decisions})
              </option>
            ))}
          </select>
        </label>
      </div>
      {o.decisions === 0 ? (
        <Card>
          <Empty title="No faculty decisions to compare yet">
            This report compares the AI's recommended marks with the marks
            faculty confirm or change on a submission's review page. Once
            faculty record decisions, agreement figures appear here.
          </Empty>
        </Card>
      ) : (
        <>
          {reading && (
            <p className="agreement-reading" data-testid="agreement-reading">
              {reading}
            </p>
          )}
          <div className="stat-row">
            <div className="stat-tile tone-accent">
              <span>Within 10% of faculty</span>
              <strong>{percent(o.within_10_rate)}</strong>
              <small>Of {o.decisions} criterion marks</small>
            </div>
            <div className="stat-tile">
              <span>Exact agreement</span>
              <strong>{percent(o.exact_rate)}</strong>
              <small>Same marks, to 0.01</small>
            </div>
            <div className="stat-tile">
              <span>Mean difference</span>
              <strong>
                {o.mean_abs_diff_percent === null
                  ? "n/a"
                  : `${o.mean_abs_diff_percent}%`}
              </strong>
              <small>
                {o.mean_abs_diff} marks on average · {leanText(o)}
              </small>
            </div>
            <div className="stat-tile">
              <span>Override rate</span>
              <strong>{percent(o.override_rate)}</strong>
              <small>How often faculty changed the AI's marks</small>
            </div>
            <div className="stat-tile">
              <span>Weighted kappa</span>
              <strong>{o.kappa === null ? "n/a" : o.kappa.toFixed(2)}</strong>
              <small>
                {kappaLabel(o.kappa)} {bucketsText(o.kappa_buckets)}
              </small>
            </div>
          </div>
          <Card title="By criterion">
            <table className="table">
              <thead>
                <tr>
                  <th>Criterion</th>
                  {METRIC_HEADS.map((h) => (
                    <th key={h}>{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {data.per_criterion.map((c) => (
                  <tr key={`${c.key}-${c.name}`}>
                    <td>
                      <strong>{c.name}</strong>
                    </td>
                    <MetricCells m={c} />
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>
          <Card title="By AI engine">
            <table className="table">
              <thead>
                <tr>
                  <th>Engine</th>
                  {METRIC_HEADS.map((h) => (
                    <th key={h}>{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {data.per_engine.map((en) => (
                  <tr key={`${en.provider}-${en.model}`}>
                    <td>
                      <strong>{en.label}</strong>
                    </td>
                    <MetricCells m={en} />
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>
        </>
      )}
      <Card title="How these figures are worked out">
        <ul className="agreement-method">
          <li>
            Each row is the latest faculty decision on one criterion of one
            submission.
          </li>
          <li>
            Within 10% means the faculty mark is no more than a tenth of the
            criterion's maximum away from the AI's. Exact means the same mark,
            to 0.01.
          </li>
          <li>
            Lean is the AI's mark minus the faculty mark, on average. Generous
            means the AI gave more than faculty did.
          </li>
          <li>
            Kappa is quadratic weighted kappa. Marks are grouped into the
            rubric's four bands (80, 60 and 40 percent cut points) when every
            criterion in the group has them, otherwise into five equal ranges. 1
            is perfect agreement and 0 is what chance alone would give.
          </li>
          <li>
            The CSV has one row per decision with marks, engine and reviewer
            role. It holds no student names and no faculty reasons.
          </li>
        </ul>
      </Card>
    </>
  );
}
