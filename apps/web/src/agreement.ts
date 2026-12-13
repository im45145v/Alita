export interface AgreementMetrics {
  decisions: number;
  exact_rate: number | null;
  within_10_rate: number | null;
  mean_abs_diff: number | null;
  mean_abs_diff_percent: number | null;
  mean_signed_diff: number | null;
  mean_signed_diff_percent: number | null;
  override_rate: number | null;
  kappa: number | null;
  kappa_buckets: "rubric_bands" | "equal_fifths" | null;
}

export interface CriterionAgreement extends AgreementMetrics {
  key: string;
  name: string;
}

export interface EngineAgreement extends AgreementMetrics {
  provider: string;
  model: string;
  label: string;
}

export interface AgreementReport {
  scope: "institution" | "my_courses";
  filters: {
    assignment_id: string | null;
    provider: string | null;
    model: string | null;
  };
  assignments: { id: string; title: string; course_code: string | null }[];
  engines: {
    provider: string;
    model: string;
    label: string;
    decisions: number;
  }[];
  overall: AgreementMetrics;
  per_criterion: CriterionAgreement[];
  per_engine: EngineAgreement[];
}

/** A lean smaller than this share of the maximum is treated as no lean. */
export const LEAN_THRESHOLD_PERCENT = 5;
/** Below this many decisions the reading says it is an early read. */
export const EARLY_READ_DECISIONS = 30;

export function percent(rate: number | null): string {
  return rate === null ? "n/a" : `${Math.round(rate * 100)}%`;
}

export function leanText(m: AgreementMetrics): string {
  if (m.mean_signed_diff === null || m.mean_signed_diff_percent === null)
    return "n/a";
  const p = m.mean_signed_diff_percent;
  if (Math.abs(p) < LEAN_THRESHOLD_PERCENT) return "No clear lean";
  const marks = Math.abs(m.mean_signed_diff);
  return `${p > 0 ? "Generous" : "Harsh"} by ${marks} marks (${Math.abs(p)}% of max)`;
}

/** Usual reading of a kappa value (Landis and Koch). */
export function kappaLabel(kappa: number | null): string {
  if (kappa === null) return "Not enough spread to measure";
  if (kappa < 0) return "Worse than chance";
  if (kappa <= 0.2) return "Slight";
  if (kappa <= 0.4) return "Fair";
  if (kappa <= 0.6) return "Moderate";
  if (kappa <= 0.8) return "Substantial";
  return "Almost perfect";
}

export function bucketsText(buckets: AgreementMetrics["kappa_buckets"]) {
  if (buckets === "rubric_bands") return "on the rubric's four bands";
  if (buckets === "equal_fifths") return "on five equal mark ranges";
  return "";
}

/** One plain-language sentence summarising the report, or null when there
 * is nothing to read yet. */
export function agreementReading(report: AgreementReport): string | null {
  const o = report.overall;
  if (!o.decisions || o.within_10_rate === null) return null;
  let text = `The AI was within 10% of faculty on ${percent(o.within_10_rate)} of marks`;
  const leaning = report.per_criterion
    .filter(
      (c) =>
        c.mean_signed_diff_percent !== null &&
        Math.abs(c.mean_signed_diff_percent) >= LEAN_THRESHOLD_PERCENT,
    )
    .sort(
      (a, b) =>
        Math.abs(b.mean_signed_diff_percent ?? 0) -
        Math.abs(a.mean_signed_diff_percent ?? 0),
    );
  const top = leaning[0];
  if (top) {
    const way = (top.mean_signed_diff_percent ?? 0) > 0 ? "generous" : "harsh";
    text += `; it tends to be ${way} on ${top.name}`;
  } else {
    text += ", with no clear lean towards generous or harsh marks";
  }
  text += ".";
  if (o.decisions < EARLY_READ_DECISIONS)
    text += ` This is based on ${o.decisions} decision${
      o.decisions === 1 ? "" : "s"
    }, so treat it as an early read.`;
  return text;
}

export function agreementQuery(filters: {
  assignment: string;
  engine: string;
}): string {
  const params = new URLSearchParams();
  if (filters.assignment) params.set("assignment_id", filters.assignment);
  if (filters.engine) {
    const [provider, ...rest] = filters.engine.split("\n");
    params.set("provider", provider);
    params.set("model", rest.join("\n"));
  }
  const qs = params.toString();
  return qs ? `?${qs}` : "";
}
