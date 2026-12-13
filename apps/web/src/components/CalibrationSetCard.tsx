import { useState } from "react";
import { api } from "../api";
import type { CalibrationSet } from "../calibration";
import { formatDate } from "../format";
import { useApi } from "../hooks";
import { Card, ErrorNote, Loading } from "./ui";

/** Course faculty add submissions to the assessment's blind calibration set
 * by random sample. Student names are not shown. */
export default function CalibrationSetCard({
  assignmentId,
}: {
  assignmentId: string;
}) {
  const path = `/assignments/${assignmentId}/calibration`;
  const { data, setData, error } = useApi<CalibrationSet>(path);
  const [size, setSize] = useState("5");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  if (error) return <ErrorNote message={error} />;
  if (!data) return <Loading />;

  const add = async () => {
    const n = Number(size);
    if (!Number.isInteger(n) || n < 1 || n > data.max_sample) {
      setMessage(`Enter a whole number from 1 to ${data.max_sample}.`);
      return;
    }
    setBusy(true);
    setMessage(null);
    try {
      setData(await api<CalibrationSet>(path, { body: { sample_size: n } }));
    } catch (err) {
      setMessage((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card
      title="Blind calibration set"
      action={
        <a className="btn btn-secondary btn-sm" href="#/calibration">
          Blind marking
        </a>
      }
    >
      <p className="muted">
        Faculty mark calibration items without seeing the AI's marks, so the AI
        agreement report can show agreement that the AI's marks did not
        influence. Faculty who have opened a submission's review page or
        recorded decisions on it cannot mark it blind, so mark items before
        reviewing them. Blind marks never change a student's result.
      </p>
      {data.items.length > 0 && (
        <table className="table">
          <thead>
            <tr>
              <th>Item</th>
              <th>Chosen</th>
              <th>Added</th>
              <th>Faculty who marked it blind</th>
            </tr>
          </thead>
          <tbody>
            {data.items.map((i) => (
              <tr key={i.id}>
                <td>
                  <a href={`#/calibration/${i.id}`}>{i.label}</a>
                </td>
                <td>{i.how === "random" ? "At random" : "Picked"}</td>
                <td>{formatDate(i.added_at)}</td>
                <td>{i.blind_markers}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {data.candidates > 0 ? (
        <div className="form-actions">
          <label>
            Add at random
            <input
              type="number"
              min={1}
              max={data.max_sample}
              value={size}
              onChange={(e) => setSize(e.target.value)}
              aria-label="Number of submissions to add"
            />
          </label>
          <button className="btn btn-secondary" onClick={add} disabled={busy}>
            Add submissions
          </button>
          <span className="muted">
            {data.candidates} submission{data.candidates === 1 ? "" : "s"} with
            AI marks not yet in the set
          </span>
        </div>
      ) : (
        <p className="muted">No submissions with AI marks are left to add.</p>
      )}
      <ErrorNote message={message} />
    </Card>
  );
}
