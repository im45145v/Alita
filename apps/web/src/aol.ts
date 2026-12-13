/** Assurance of learning: types and page logic for the learning goals and
 * report pages. Kept free of React so it can be tested on its own. */

export interface LearningGoal {
  id: string;
  code: string;
  title: string;
  description: string;
  active: boolean;
  mapped_criteria?: number;
}

export interface AolStats {
  students_assessed: number;
  mean_percent: number | null;
  below_count: number;
  meets_count: number;
  exceeds_count: number;
  below_share: number | null;
  meets_share: number | null;
  exceeds_share: number | null;
  meets_or_exceeds_share: number | null;
}

export interface AolCourseRow extends AolStats {
  course_id: string;
  course_code: string;
  course_name: string;
  term_id: string | null;
  term: string | null;
}

export interface AolGoal {
  id: string;
  code: string;
  title: string;
  description: string;
  mapped_criteria: number;
  overall: AolStats | null;
  courses: AolCourseRow[];
}

export interface Thresholds {
  meets_at: number;
  exceeds_at: number;
}

export interface AolReport {
  thresholds: Thresholds;
  results_counted: number;
  goals: AolGoal[];
}

export interface MappingCriterion {
  id: string;
  key: string;
  name: string;
  max_marks: number;
  goal_ids: string[];
}

export interface MappingAssignment {
  id: string;
  title: string;
  status: string;
  course: { id: string; code: string; name: string };
  released_results: number;
  rubrics: {
    id: string;
    version: number;
    status: string;
    content_hash: string | null;
    criteria: MappingCriterion[];
  }[];
}

export const ALL_TERMS = "";

/** Terms that appear in the report, sorted by name. */
export function termOptions(report: AolReport): { id: string; name: string }[] {
  const seen = new Map<string, string>();
  for (const goal of report.goals)
    for (const row of goal.courses)
      if (row.term_id && row.term) seen.set(row.term_id, row.term);
  return [...seen.entries()]
    .map(([id, name]) => ({ id, name }))
    .sort((a, b) => a.name.localeCompare(b.name));
}

/** Course rows of a goal for one term, or all of them. */
export function rowsForTerm(goal: AolGoal, termId: string): AolCourseRow[] {
  if (termId === ALL_TERMS) return goal.courses;
  return goal.courses.filter((row) => row.term_id === termId);
}

export function share(value: number | null): string {
  return value === null ? "n/a" : `${value}%`;
}

/** "3 (50%)": a band's count with its share of students assessed. */
export function countWithShare(count: number, value: number | null): string {
  return value === null ? String(count) : `${count} (${value}%)`;
}

export function thresholdError(meets: number, exceeds: number): string | null {
  if (!Number.isFinite(meets) || !Number.isFinite(exceeds))
    return "Enter both thresholds as numbers.";
  if (meets <= 0 || exceeds > 100)
    return "Thresholds must be between 1 and 100 percent.";
  if (meets >= exceeds)
    return "The exceeds threshold must be higher than the meets threshold.";
  return null;
}

/** Add or remove one goal from a criterion's mapping. */
export function toggleGoal(goalIds: string[], goalId: string): string[] {
  return goalIds.includes(goalId)
    ? goalIds.filter((id) => id !== goalId)
    : [...goalIds, goalId];
}

/** Goals to offer on a criterion: every active goal, plus any retired goal
 * it is still mapped to (so the mapping stays visible and removable). */
export function goalsForCriterion(
  goals: LearningGoal[],
  criterion: MappingCriterion,
): LearningGoal[] {
  return goals.filter((g) => g.active || criterion.goal_ids.includes(g.id));
}

export const CSV_URL = "/api/v1/admin/aol/report.csv";
