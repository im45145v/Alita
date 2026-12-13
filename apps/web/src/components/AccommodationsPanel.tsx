import { useState } from "react";
import { api } from "../api";
import {
  TIME_MULTIPLIERS,
  multiplierLabel,
  staffSummary,
  type Accommodation,
} from "../accommodations";
import { useApi } from "../hooks";
import type { CourseAccommodations } from "../types";
import { Badge, Card, Empty, ErrorNote, Loading } from "./ui";

type Draft = { time_multiplier: number; typed_allowed: boolean; note: string };

function draftFor(a: Accommodation | null): Draft {
  return {
    time_multiplier: a?.time_multiplier ?? 1,
    typed_allowed: a?.typed_allowed ?? false,
    note: a?.note ?? "",
  };
}

/** Course staff (faculty of the course, or an institution admin): viva
 * accommodations per student. The server applies them; the note is never
 * shown to the student. */
export default function AccommodationsPanel({
  courseId,
}: {
  courseId: string;
}) {
  const { data, error, setData } = useApi<CourseAccommodations>(
    `/courses/${courseId}/accommodations`,
  );
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState<Draft>(draftFor(null));
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);

  if (error) return <ErrorNote message={error} />;
  if (!data) return <Loading />;

  const replace = (studentId: string, next: Accommodation | null) =>
    setData({
      ...data,
      students: data.students.map((row) =>
        row.student.id === studentId ? { ...row, accommodation: next } : row,
      ),
    });

  const save = async (studentId: string, name: string) => {
    setBusy(true);
    setProblem(null);
    setSaved(null);
    try {
      const res = await api<{ accommodation: Accommodation | null }>(
        `/courses/${courseId}/accommodations/${studentId}`,
        { method: "PUT", body: draft },
      );
      replace(studentId, res.accommodation);
      setEditing(null);
      setSaved(`Saved accommodations for ${name}.`);
    } catch (err) {
      setProblem((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const remove = async (studentId: string, name: string) => {
    setBusy(true);
    setProblem(null);
    setSaved(null);
    try {
      await api(`/courses/${courseId}/accommodations/${studentId}`, {
        method: "DELETE",
      });
      replace(studentId, null);
      setEditing(null);
      setSaved(`Removed accommodations for ${name}.`);
    } catch (err) {
      setProblem((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card title={`Viva accommodations · ${data.course.code}`}>
      <p className="muted">
        Extra time raises the limit on each recorded answer. Typed answers let
        the student type instead of recording, with no reason needed and no
        integrity signal. Faculty see that an accommodation applied. The student
        sees only what applies to them. The note is for staff only. Every change
        is recorded in the audit trail.
      </p>
      <ErrorNote message={problem} />
      {saved && (
        <p className="muted" role="status">
          {saved}
        </p>
      )}
      {data.students.length === 0 ? (
        <Empty title="No students enrolled in this course" />
      ) : (
        <table className="table">
          <thead>
            <tr>
              <th>Student</th>
              <th>Accommodations</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {data.students.map(({ student, accommodation, is_self }) => (
              <tr key={student.id} data-testid={`accommodation-${student.id}`}>
                <td>
                  <strong>{student.name}</strong>
                  <small className="block muted">{student.email}</small>
                </td>
                <td>
                  {editing === student.id ? (
                    <div className="accommodation-form">
                      <label>
                        Time on each answer
                        <select
                          value={draft.time_multiplier}
                          onChange={(e) =>
                            setDraft({
                              ...draft,
                              time_multiplier: Number(e.target.value),
                            })
                          }
                        >
                          {TIME_MULTIPLIERS.map((m) => (
                            <option key={m} value={m}>
                              {multiplierLabel(m)}
                            </option>
                          ))}
                        </select>
                      </label>
                      <label className="consent">
                        <input
                          type="checkbox"
                          checked={draft.typed_allowed}
                          onChange={(e) =>
                            setDraft({
                              ...draft,
                              typed_allowed: e.target.checked,
                            })
                          }
                        />
                        <span>Allow typed answers</span>
                      </label>
                      <label>
                        Staff note (not shown to the student)
                        <textarea
                          rows={2}
                          maxLength={500}
                          value={draft.note}
                          onChange={(e) =>
                            setDraft({ ...draft, note: e.target.value })
                          }
                        />
                      </label>
                    </div>
                  ) : accommodation && accommodation.active ? (
                    <>
                      <Badge tone="info">{staffSummary(accommodation)}</Badge>
                      {accommodation.note && (
                        <small className="block muted">
                          Note: {accommodation.note}
                        </small>
                      )}
                    </>
                  ) : accommodation?.note ? (
                    <small className="muted">
                      None. Note: {accommodation.note}
                    </small>
                  ) : (
                    <span className="muted">None</span>
                  )}
                </td>
                <td className="right">
                  {is_self ? (
                    <small className="muted">
                      This is you. Ask other course staff or an admin.
                    </small>
                  ) : editing === student.id ? (
                    <>
                      <button
                        className="btn btn-primary btn-sm"
                        disabled={busy}
                        onClick={() => void save(student.id, student.name)}
                      >
                        Save
                      </button>{" "}
                      {accommodation && (
                        <button
                          className="btn btn-secondary btn-sm"
                          disabled={busy}
                          onClick={() => void remove(student.id, student.name)}
                        >
                          Remove
                        </button>
                      )}{" "}
                      <button
                        className="btn btn-ghost btn-sm"
                        disabled={busy}
                        onClick={() => setEditing(null)}
                      >
                        Cancel
                      </button>
                    </>
                  ) : (
                    <button
                      className="btn btn-secondary btn-sm"
                      disabled={busy}
                      onClick={() => {
                        setDraft(draftFor(accommodation));
                        setProblem(null);
                        setEditing(student.id);
                      }}
                    >
                      {accommodation ? "Change" : "Set"}
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  );
}
