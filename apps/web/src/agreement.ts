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
  blind?: BlindAgreement | BlindWithheld;
  gap_by_group?: GapByGroup;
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

/** Agreement between the AI and blind faculty marks on calibration items. */
export interface BlindAgreement {
  withheld?: false;
  calibration_items: number;
  marked_items: number;
  overall: AgreementMetrics;
  per_criterion: CriterionAgreement[];
  per_engine: EngineAgreement[];
  /** The usual (unblind) figures on the same calibration submissions. */
  unblind_same_submissions: AgreementMetrics;
}

/** Blind figures held back because the viewer can still mark calibration
 * items blind and has not marked them all yet. */
export interface BlindWithheld {
  withheld: true;
  reason: string;
  calibration_items: number;
  to_mark: number;
}

export function blindWithheld(
  b: BlindAgreement | BlindWithheld | undefined,
): b is BlindWithheld {
  return !!b && b.withheld === true;
}

export interface BlindGapRow {
  key: string;
  name: string;
  unblind: AgreementMetrics | null;
  blind: AgreementMetrics;
}

/** One row per criterion that has blind marks, beside its unblind figures. */
export function blindGapRows(
  unblind: CriterionAgreement[],
  blind: CriterionAgreement[],
): BlindGapRow[] {
  const byKey = new Map(unblind.map((c) => [`${c.key}\n${c.name}`, c]));
  return blind.map((b) => ({
    key: b.key,
    name: b.name,
    unblind: byKey.get(`${b.key}\n${b.name}`) ?? null,
    blind: b,
  }));
}

/** Points by which within-10% agreement drops when faculty mark blind, or
 * null when either side has nothing to compare. */
export function blindGapPoints(
  unblind: AgreementMetrics | null,
  blind: AgreementMetrics,
): number | null {
  if (!unblind || unblind.within_10_rate === null) return null;
  if (blind.within_10_rate === null) return null;
  return Math.round((unblind.within_10_rate - blind.within_10_rate) * 100);
}

export function blindReading(report: AgreementReport): string | null {
  const b = report.blind;
  if (
    !b ||
    blindWithheld(b) ||
    !b.overall.decisions ||
    b.overall.within_10_rate === null
  )
    return null;
  let text = `On blind marks the AI was within 10% of faculty on ${percent(
    b.overall.within_10_rate,
  )} of marks`;
  const gap = blindGapPoints(report.overall, b.overall);
  if (gap !== null) {
    if (gap > 0)
      text += `, ${gap} points lower than when faculty could see the AI's marks`;
    else if (gap < 0)
      text += `, ${-gap} points higher than when faculty could see the AI's marks`;
    else text += ", the same as when faculty could see the AI's marks";
  }
  text += ".";
  if (b.overall.decisions < EARLY_READ_DECISIONS)
    text += ` This is based on ${b.overall.decisions} blind mark${
      b.overall.decisions === 1 ? "" : "s"
    }, so treat it as an early read.`;
  return text;
}

/** Figures for one group in the gap-by-group view. Every figure is null
 * when the group is hidden. */
export interface GapGroup {
  key: string;
  label: string;
  hidden: "fewer_than_min_students" | "protects_smaller_group" | null;
  note: string | null;
  students: number | null;
  decisions: number | null;
  mean_gap_percent: number | null;
  within_one_band_rate: number | null;
  rest_mean_gap_percent: number | null;
  gap_vs_rest_points: number | null;
}

export interface GapByGroup {
  min_students: number;
  overall: {
    students: number;
    decisions: number;
    mean_gap_percent: number | null;
    within_one_band_rate: number | null;
  };
  dimensions: { key: string; label: string; groups: GapGroup[] }[];
}

/** The AI's mean gap from faculty for a group, in plain words. */
export function meanGapText(p: number | null): string {
  if (p === null) return "n/a";
  if (Math.abs(p) < 0.05) return "No gap";
  return `${p > 0 ? "Higher" : "Lower"} by ${Math.abs(p)}% of max`;
}

/** How a group's gap compares with every other decision in view. */
export function gapVsRestText(points: number | null): string {
  if (points === null) return "n/a";
  if (Math.abs(points) < LEAN_THRESHOLD_PERCENT) return "Close to the rest";
  return `${Math.abs(points)} points ${points > 0 ? "more generous" : "harsher"} than for the rest`;
}

/** What a hidden group shows in place of figures. */
export function hiddenText(g: GapGroup, minStudents: number): string {
  if (g.hidden === "fewer_than_min_students")
    return `Fewer than ${minStudents} students`;
  return "Hidden so a smaller group cannot be worked out";
}
