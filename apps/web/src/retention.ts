/** Recording retention: types and wording for the admin policy card and the
 * "recording deleted" notes. Kept free of React so it can be tested alone. */
import { formatDate } from "./format";

export interface PurgeCounts {
  policy_days: number | null;
  dry_run: boolean;
  cutoff: string | null;
  deleted: number;
  already_missing: number;
  not_yet_due: number;
  kept_unreleased: number;
  skipped_invalid_key: number;
  /** Of those deleted: due on the shorter period the student agreed to at
   * consent. Missing from runs before it was counted. */
  held_to_notice?: number;
}

export interface RetentionView {
  recording_days: number | null;
  minimum_days: number;
  maximum_days: number;
  deleted_total: number;
  next_purge: PurgeCounts | null;
  last_purge: (PurgeCounts & { ran_at: string }) | null;
}

export function deletedNote(deletedAt: string): string {
  return `Recording deleted on ${formatDate(deletedAt)} under the institution's retention policy.`;
}

export function policySummary(days: number | null): string {
  if (days === null)
    return "Recordings are kept. Nothing is deleted automatically, except where a student agreed to a set period when they consented.";
  return `Recordings are deleted ${days} days after the result is released, or sooner if the student agreed to a shorter period when they consented. Recordings of results that are not released are never deleted.`;
}

/** Validation message for the days field, or null when it can be saved. An
 * empty field means keep recordings. */
export function daysError(
  value: string,
  min: number,
  max: number,
): string | null {
  const text = value.trim();
  if (!text) return null;
  const n = Number(text);
  if (!Number.isInteger(n)) return "Enter a whole number of days.";
  if (n < min || n > max) return `Enter between ${min} and ${max} days.`;
  return null;
}

export function parseDays(value: string): number | null {
  const text = value.trim();
  return text ? Number(text) : null;
}

export function purgeSummary(p: PurgeCounts, dryRun: boolean): string {
  const verb = dryRun ? "would delete" : "deleted";
  const parts = [`${verb} ${p.deleted} recording${p.deleted === 1 ? "" : "s"}`];
  if (p.held_to_notice)
    parts.push(
      `${p.held_to_notice} of them on the shorter period the student agreed to`,
    );
  if (p.already_missing)
    parts.push(`${p.already_missing} already missing from storage`);
  parts.push(`${p.not_yet_due} not yet due`);
  parts.push(`${p.kept_unreleased} kept because the result is not released`);
  if (p.skipped_invalid_key)
    parts.push(
      `${p.skipped_invalid_key} skipped (stored outside this institution)`,
    );
  return parts.join(", ");
}

/** Short form of the notice a student agreed to, for the faculty review
 * line: "deleted 365 days after release". */
export function agreedSummary(notice: {
  recording_days: number | null;
}): string {
  if (notice.recording_days === null)
    return "kept until the institution deletes them";
  return `deleted ${notice.recording_days} days after release`;
}

/** What a student is told about their own viva recordings, or null when
 * there is nothing to say (no recordings deleted and no policy). */
export function studentRecordingNote(sub: {
  interview: {
    recordings?: { deleted_at: string | null; retention_days: number | null };
  } | null;
  result: unknown;
}): string | null {
  const rec = sub.interview?.recordings;
  if (!rec) return null;
  if (rec.deleted_at)
    return `Your viva recordings were deleted on ${formatDate(rec.deleted_at)} under the institution's retention policy. The transcript of your answers is kept.`;
  if (rec.retention_days !== null && sub.result)
    return `Your viva recordings are kept for ${rec.retention_days} days after your result was released, then deleted under the institution's retention policy. The transcript of your answers is kept.`;
  return null;
}
