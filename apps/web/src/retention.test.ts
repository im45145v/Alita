import { describe, expect, it } from "vitest";
import {
  agreedSummary,
  daysError,
  deletedNote,
  parseDays,
  policySummary,
  purgeSummary,
  studentRecordingNote,
} from "./retention";

const counts = {
  policy_days: 365,
  dry_run: false,
  cutoff: null,
  deleted: 1,
  already_missing: 2,
  not_yet_due: 3,
  kept_unreleased: 4,
  skipped_invalid_key: 0,
};

describe("recording retention wording", () => {
  it("says when a recording was deleted and why", () => {
    expect(deletedNote("2027-06-01T12:00:00+00:00")).toBe(
      "Recording deleted on 1 Jun 2027 under the institution's retention policy.",
    );
  });

  it("describes the policy, keeping by default", () => {
    expect(policySummary(null)).toContain("Nothing is deleted automatically");
    expect(policySummary(365)).toContain("deleted 365 days after the result");
    expect(policySummary(365)).toContain("sooner if the student agreed");
  });

  it("validates days, with empty meaning keep", () => {
    expect(daysError("", 30, 3650)).toBeNull();
    expect(daysError(" 30 ", 30, 3650)).toBeNull();
    expect(daysError("29", 30, 3650)).toBe("Enter between 30 and 3650 days.");
    expect(daysError("3651", 30, 3650)).toBe("Enter between 30 and 3650 days.");
    expect(daysError("40.5", 30, 3650)).toBe("Enter a whole number of days.");
    expect(parseDays("")).toBeNull();
    expect(parseDays("90")).toBe(90);
  });

  it("summarises a purge", () => {
    expect(purgeSummary(counts, false)).toBe(
      "deleted 1 recording, 2 already missing from storage, 3 not yet due, 4 kept because the result is not released",
    );
    expect(purgeSummary({ ...counts, deleted: 2 }, true)).toMatch(
      /^would delete 2 recordings/,
    );
    expect(
      purgeSummary({ ...counts, deleted: 2, held_to_notice: 1 }, true),
    ).toMatch(
      /^would delete 2 recordings, 1 of them on the shorter period the student agreed to, /,
    );
  });

  it("tells the student about their own recordings", () => {
    const interview = (deleted_at: string | null, days: number | null) => ({
      recordings: { deleted_at, retention_days: days },
    });
    expect(
      studentRecordingNote({ interview: interview(null, null), result: {} }),
    ).toBeNull();
    expect(
      studentRecordingNote({ interview: interview(null, 90), result: null }),
    ).toBeNull();
    expect(
      studentRecordingNote({ interview: interview(null, 90), result: {} }),
    ).toContain("kept for 90 days after your result was released");
    expect(
      studentRecordingNote({
        interview: interview("2027-06-01T12:00:00+00:00", 90),
        result: {},
      }),
    ).toContain("deleted on 1 Jun 2027");
    expect(studentRecordingNote({ interview: null, result: null })).toBeNull();
  });
});

describe("agreedSummary", () => {
  it("says what the student agreed to", () => {
    expect(agreedSummary({ recording_days: 365 })).toBe(
      "deleted 365 days after release",
    );
    expect(agreedSummary({ recording_days: null })).toBe(
      "kept until the institution deletes them",
    );
  });
});
