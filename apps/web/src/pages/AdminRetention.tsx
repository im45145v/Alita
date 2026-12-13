import { useState } from "react";
import { api } from "../api";
import { Card, ErrorNote, Loading } from "../components/ui";
import { formatDate } from "../format";
import { useApi } from "../hooks";
import {
  daysError,
  parseDays,
  policySummary,
  purgeSummary,
  type RetentionView,
} from "../retention";

/** Institution admin: how long viva recordings are kept, what the next purge
 * would delete and what the last one did. The purge itself runs on the
 * server on a schedule (python -m alita.retention purge). */
export function RecordingRetention({ canManage }: { canManage: boolean }) {
  const { data, error, setData } = useApi<RetentionView>("/admin/retention");
  const [days, setDays] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  if (error) return <ErrorNote message={error} />;
  if (!data) return <Loading />;
  const value = days ?? (data.recording_days?.toString() || "");

  const save = async () => {
    const message = daysError(value, data.minimum_days, data.maximum_days);
    setProblem(message);
    setSaved(null);
    if (message) return;
    setBusy(true);
    try {
      const next = await api<RetentionView>("/admin/retention", {
        method: "PUT",
        body: { recording_days: parseDays(value) },
      });
      setData(next);
      setDays(null);
      setSaved("Retention policy saved.");
    } catch (err) {
      setProblem((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card title="Recording retention">
      <p data-testid="retention-summary">
        {policySummary(data.recording_days)}
      </p>
      <p className="muted">
        Video recordings of faces and voices are sensitive personal data under
        the DPDP Act 2023. Deleting a recording keeps its transcript, the AI
        analysis, faculty decisions and the result. Faculty and students then
        see the date it was deleted.
      </p>
      {canManage && (
        <div className="aol-controls">
          <label>
            Days to keep after release
            <input
              type="number"
              min={data.minimum_days}
              max={data.maximum_days}
              placeholder="Keep"
              value={value}
              onChange={(e) => setDays(e.target.value)}
              aria-label="Days to keep recordings after the result is released"
            />
          </label>
          <button
            className="btn btn-secondary btn-sm"
            disabled={busy}
            onClick={() => void save()}
          >
            Save policy
          </button>
          <small className="muted">
            Leave empty to keep recordings. Minimum {data.minimum_days} days.
          </small>
        </div>
      )}
      <ErrorNote message={problem} />
      {saved && <div className="alert alert-good">{saved}</div>}
      <dl className="retention-facts">
        <dt>Recordings deleted so far</dt>
        <dd data-testid="retention-deleted-total">{data.deleted_total}</dd>
        {data.next_purge && (
          <>
            <dt>Next purge</dt>
            <dd>{purgeSummary(data.next_purge, true)}</dd>
          </>
        )}
        <dt>Last purge</dt>
        <dd data-testid="retention-last-purge">
          {data.last_purge
            ? `${formatDate(data.last_purge.ran_at, true)}: ${purgeSummary(data.last_purge, false)}`
            : "No purge has run yet."}
        </dd>
      </dl>
    </Card>
  );
}
