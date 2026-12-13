import { useState } from "react";
import {
  agreementQuery,
  agreementReading,
  blindGapPoints,
  blindGapRows,
  blindReading,
  blindWithheld,
  bucketsText,
  gapVsRestText,
  hiddenText,
  kappaLabel,
  meanGapText,
  leanText,
  percent,
  type AgreementMetrics,
  type AgreementReport,
  type BlindAgreement,
  type BlindWithheld,
  type GapByGroup,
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

function gapText(points: number | null): string {
  if (points === null) return "n/a";
  if (points === 0) return "No change";
  return points > 0 ? `${points} points lower` : `${-points} points higher`;
}

function BlindWithheldCard({ blind }: { blind: BlindWithheld }) {
  return (
    <Card title="Blind calibration">
      <Empty title="Blind figures wait for your blind marks">
        These figures put the AI's marks beside colleagues' blind marks, so they
        are shown once you have blind-marked every calibration item you can mark
        in this view. {blind.to_mark} of {blind.calibration_items} calibration
        item{blind.calibration_items === 1 ? "" : "s"} still to mark on the
        Blind marking page. Seeing the figures makes your blind marks final.
      </Empty>
    </Card>
  );
}

function BlindCard({
  report,
  blind,
  qs,
}: {
  report: AgreementReport;
  blind: BlindAgreement;
  qs: string;
}) {
  const b = blind.overall;
  const reading = blindReading(report);
  const rows = blindGapRows(report.per_criterion, blind.per_criterion);
  return (
    <Card
      title="Blind calibration"
      action={
        b.decisions > 0 && (
          <a
            className="btn btn-secondary btn-sm"
            href={`/api/v1/analytics/agreement/blind.csv${qs}`}
            download="ai-agreement-blind.csv"
          >
            Download blind CSV
          </a>
        )
      }
    >
      {b.decisions === 0 ? (
        <Empty title="No blind marks yet">
          Faculty see the AI's marks when they decide, which can pull their
          marks towards the AI. To measure agreement without that pull, add
          submissions to an assessment's calibration set and mark them on the
          Blind marking page. {blind.calibration_items} calibration item
          {blind.calibration_items === 1 ? "" : "s"} in this view.
        </Empty>
      ) : (
        <>
          {reading && (
            <p className="agreement-reading" data-testid="blind-reading">
              {reading}
            </p>
          )}
          <p className="muted">
            {blind.marked_items} of {blind.calibration_items} calibration items
            marked blind.
          </p>
          <table className="table">
            <thead>
              <tr>
                <th />
                <th>Marks</th>
                <th>Within 10%</th>
                <th>Exact</th>
                <th>Lean</th>
                <th>Kappa</th>
              </tr>
            </thead>
            <tbody>
              {(
                [
                  [
                    "Faculty saw the AI's marks (all decisions)",
                    report.overall,
                  ],
                  [
                    "Faculty saw the AI's marks (same submissions)",
                    blind.unblind_same_submissions,
                  ],
                  ["Blind marks", b],
                ] as [string, AgreementMetrics][]
              ).map(([label, m]) => (
                <tr key={label}>
                  <td>
                    <strong>{label}</strong>
                  </td>
                  <td>{m.decisions}</td>
                  <td>{percent(m.within_10_rate)}</td>
                  <td>{percent(m.exact_rate)}</td>
                  <td>{leanText(m)}</td>
                  <td>{m.kappa === null ? "n/a" : m.kappa.toFixed(2)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <h4>By criterion</h4>
          <table className="table">
            <thead>
              <tr>
                <th>Criterion</th>
                <th>Within 10%, AI marks seen</th>
                <th>Within 10%, blind</th>
                <th>Blind compared with seen</th>
                <th>Blind marks</th>
                <th>Blind kappa</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={`${r.key}-${r.name}`}>
                  <td>
                    <strong>{r.name}</strong>
                  </td>
                  <td>
                    {r.unblind ? percent(r.unblind.within_10_rate) : "n/a"}
                  </td>
                  <td>{percent(r.blind.within_10_rate)}</td>
                  <td>{gapText(blindGapPoints(r.unblind, r.blind))}</td>
                  <td>{r.blind.decisions}</td>
                  <td>
                    {r.blind.kappa === null ? "n/a" : r.blind.kappa.toFixed(2)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <h4>By AI engine</h4>
          <table className="table">
            <thead>
              <tr>
                <th>Engine</th>
                {METRIC_HEADS.map((h) => (
                  <th key={h}>
                    {h === "Override rate" ? "Differs from AI" : h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {blind.per_engine.map((en) => (
                <tr key={`${en.provider}-${en.model}`}>
                  <td>
                    <strong>{en.label}</strong>
                  </td>
                  <MetricCells m={en} />
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </Card>
  );
}

function GapCard({ gap, qs }: { gap: GapByGroup; qs: string }) {
  return (
    <Card
      title="Gap by group"
      action={
        <a
          className="btn btn-secondary btn-sm"
          href={`/api/v1/analytics/agreement/gap.csv${qs}`}
          download="ai-gap-by-group.csv"
        >
          Download gap CSV
        </a>
      }
    >
      <p className="muted" data-testid="gap-caution">
        Does the AI mark one group higher or lower than faculty do, compared
        with everyone else? A gap is a prompt to look closer at that group's
        decisions, not proof of bias: groups differ in the work they hand in.
        Groups with fewer than {gap.min_students} students show no figures, so
        no one can be picked out.
      </p>
      {gap.dimensions.map((d) => (
        <div key={d.key}>
          <h4>{d.label}</h4>
          <table className="table">
            <thead>
              <tr>
                <th>Group</th>
                <th>Students</th>
                <th>Decisions</th>
                <th>AI compared with faculty</th>
                <th>Within one band</th>
                <th>Compared with the rest</th>
              </tr>
            </thead>
            <tbody>
              {d.groups.map((g) => (
                <tr key={g.key}>
                  <td>
                    <strong>{g.label}</strong>
                  </td>
                  {g.hidden ? (
                    <td colSpan={5} className="muted">
                      {hiddenText(g, gap.min_students)}
                    </td>
                  ) : (
                    <>
                      <td>{g.students}</td>
                      <td>{g.decisions}</td>
                      <td>{meanGapText(g.mean_gap_percent)}</td>
                      <td>{percent(g.within_one_band_rate)}</td>
                      <td>{gapVsRestText(g.gap_vs_rest_points)}</td>
                    </>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ))}
    </Card>
  );
}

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
          {data.gap_by_group && <GapCard gap={data.gap_by_group} qs={qs} />}
        </>
      )}
      {blindWithheld(data.blind) ? (
        <BlindWithheldCard blind={data.blind} />
      ) : (
        data.blind && <BlindCard report={data} blind={data.blind} qs={qs} />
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
            Blind marks are given on calibration items by faculty who cannot see
            the AI's marks, its evidence or other faculty marks, and who have
            not recorded a decision on that submission. The latest blind mark
            per item, criterion and faculty member counts. Blind marks are only
            for this comparison: they never change a student's result. If you
            can still mark calibration items in this view, the blind figures and
            the blind CSV are shown once your own blind marks are in, and seeing
            them makes your blind marks final.
          </li>
          <li>
            Gap by group uses the same decisions, grouped by course section, by
            how the viva was answered and by whether the student had a viva
            accommodation. The AI's gap is its mark minus the faculty decision
            as a share of the criterion's maximum, averaged over the group.
            Within one band means the two marks fall in the same or a
            neighbouring band. A group with fewer than 5 students shows no
            figures, and another group is hidden where its figures would let a
            hidden group's be worked out. Blind marks are not used here.
          </li>
          <li>
            The CSV has one row per decision with marks, engine and reviewer
            role. It holds no student names and no faculty reasons. The gap CSV
            has one row per group, with the same groups hidden.
          </li>
        </ul>
      </Card>
    </>
  );
}
