import type { QueueReason, QueueRow } from "./types";

/** Where a queue reason should open the review page. */
export function reasonLink(submissionId: string, r: QueueReason): string {
  const base = `/submissions/${submissionId}`;
  if (r.target === "report") return `${base}?panel=source`;
  if (r.turns.length) return `${base}?turn=${r.turns[0]}`;
  return base;
}

export type QueueSort = "priority" | "viva_flags";
const QUEUE_SORT_KEY = "alita.queueSort";

/** The faculty member's chosen queue order, kept so "next in queue" on the
 * review page follows the same order. */
export function savedQueueSort(): QueueSort {
  try {
    return globalThis.localStorage?.getItem(QUEUE_SORT_KEY) === "viva_flags"
      ? "viva_flags"
      : "priority";
  } catch {
    return "priority";
  }
}

export function saveQueueSort(sort: QueueSort): void {
  try {
    globalThis.localStorage?.setItem(QUEUE_SORT_KEY, sort);
  } catch {
    // Storage blocked: the order still applies on this page.
  }
}

export function queuePath(
  assignmentId: string | null | undefined,
  sort: QueueSort,
): string {
  const params = new URLSearchParams();
  if (assignmentId) params.set("assignment_id", assignmentId);
  if (sort === "viva_flags") params.set("sort", "viva_flags");
  const qs = params.toString();
  return qs ? `/review-queue?${qs}` : "/review-queue";
}

export function vivaFlagTitle(row: QueueRow): string {
  const parts = (row.viva_flag_summary ?? []).map(
    (s) => `${s.label}${s.count > 1 ? ` (${s.count})` : ""}`,
  );
  return parts.length ? parts.join(", ") : "No answer-level viva signals";
}
