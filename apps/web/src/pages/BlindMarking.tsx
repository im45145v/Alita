import { useState } from "react";
import { api } from "../api";
import {
  draftFrom,
  marksToSend,
  type BlindItem,
  type CalibrationListItem,
  type MarkDraft,
} from "../calibration";
import {
  Badge,
  Card,
  Empty,
  ErrorNote,
  Loading,
  PageHeader,
} from "../components/ui";
import { formatDate } from "../format";
import { useApi } from "../hooks";

const BLIND_NOTE =
  "Mark the work on its own. The AI's marks, its evidence and other faculty marks are not shown here, and these marks never change the student's result.";

export function BlindMarkingList() {
  const { data, error } = useApi<{ items: CalibrationListItem[] }>(
    "/calibration",
  );
  if (error) return <ErrorNote message={error} />;
  if (!data) return <Loading />;
  return (
    <>
      <PageHeader
        eyebrow="Faculty workspace"
        title="Blind marking"
        subtitle="Calibration items from the courses you teach. Your blind marks are compared with the AI's in the AI agreement report. Mark an item here before you open that submission in the review queue: once you have seen the AI's marks for it, you can no longer mark it blind."
      />
      <Card>
        {data.items.length === 0 ? (
          <Empty title="No calibration items yet">
            Add submissions to an assessment's calibration set from the
            assessment page. They then appear here for blind marking.
          </Empty>
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>Item</th>
                <th>Assessment</th>
                <th>Your blind marks</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {data.items.map((item) => (
                <tr key={item.id}>
                  <td>
                    <strong>{item.label}</strong>
                  </td>
                  <td>{item.assignment.title}</td>
                  <td>
                    {item.marked ? (
                      <Badge tone="good">
                        Marked {formatDate(item.marked_at)}
                      </Badge>
                    ) : item.can_mark ? (
                      <span className="muted">Not marked</span>
                    ) : (
                      <Badge tone="warn">Not blind for you</Badge>
                    )}
                  </td>
                  <td className="right">
                    <a
                      className="btn btn-secondary btn-sm"
                      href={`#/calibration/${item.id}`}
                    >
                      {item.can_mark && !item.marked ? "Mark" : "Open"}
                    </a>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </>
  );
}

function MarkForm({
  item,
  onSaved,
}: {
  item: BlindItem;
  onSaved: (item: BlindItem) => void;
}) {
  const [draft, setDraft] = useState<MarkDraft>(() => draftFrom(item));
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  const save = async () => {
    const payload = marksToSend(item.criteria, draft);
    if ("error" in payload) {
      setMessage(payload.error);
      return;
    }
    setBusy(true);
    setMessage(null);
    try {
      const next = await api<BlindItem>(`/calibration/${item.id}/marks`, {
        body: payload,
      });
      setSaved(true);
      onSaved(next);
    } catch (err) {
      setMessage((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      {item.criteria.map((c) => (
        <section key={c.id} className="criterion-card">
          <header>
            <div>
              <h3>{c.name}</h3>
              {c.description && <p className="muted">{c.description}</p>}
            </div>
          </header>
          {Object.keys(c.descriptors).length > 0 && (
            <dl className="blind-descriptors">
              {Object.entries(c.descriptors).map(([level, text]) => (
                <div key={level}>
                  <dt>{level}</dt>
                  <dd>{text}</dd>
                </div>
              ))}
            </dl>
          )}
          <div className="decision">
            <label>
              Your marks (out of {c.max_marks})
              <input
                type="number"
                step={0.5}
                min={0}
                max={c.max_marks}
                value={draft[c.id] ?? ""}
                disabled={!item.can_mark || busy}
                onChange={(e) => {
                  setSaved(false);
                  setDraft((d) => ({ ...d, [c.id]: e.target.value }));
                }}
              />
            </label>
          </div>
        </section>
      ))}
      <ErrorNote message={message} />
      {item.can_mark && (
        <div className="form-actions">
          <button className="btn btn-primary" onClick={save} disabled={busy}>
            Save blind marks
          </button>
          {saved && <span className="muted">Saved.</span>}
        </div>
      )}
    </>
  );
}

export default function BlindMarking({ id }: { id: string }) {
  const { data, setData, error } = useApi<BlindItem>(`/calibration/${id}`);
  const [panel, setPanel] = useState<"report" | "viva">("report");
  if (error) return <ErrorNote message={error} />;
  if (!data) return <Loading />;
  return (
    <>
      <PageHeader
        eyebrow={
          <>
            <a href="#/calibration">Blind marking</a> / {data.assignment.title}
          </>
        }
        title={data.label}
        subtitle={BLIND_NOTE}
      />
      {!data.can_mark && data.blocked_reason && (
        <p className="agreement-reading">{data.blocked_reason}</p>
      )}
      {data.marked_at && (
        <p className="muted">
          You last saved blind marks {formatDate(data.marked_at, true)}. Saving
          again replaces them in the report; earlier marks are kept on record.
        </p>
      )}
      <div className="review-layout">
        <div className="review-main">
          <MarkForm
            key={data.marked_at ?? "new"}
            item={data}
            onSaved={setData}
          />
        </div>
        <aside className="review-side">
          <div className="tabs" role="tablist">
            <button
              role="tab"
              aria-selected={panel === "report"}
              className={panel === "report" ? "active" : ""}
              onClick={() => setPanel("report")}
            >
              Submission
            </button>
            <button
              role="tab"
              aria-selected={panel === "viva"}
              className={panel === "viva" ? "active" : ""}
              onClick={() => setPanel("viva")}
            >
              Viva transcript
            </button>
          </div>
          <div className="side-scroll">
            {panel === "report" && (
              <>
                {data.note && (
                  <p className="prose">
                    <strong>Student note:</strong> {data.note}
                  </p>
                )}
                {data.report.length === 0 && (
                  <Empty title="No text could be read from the submission" />
                )}
                {data.report.map((c, i) => (
                  <div key={i} className="chunk">
                    <span className="chunk-loc">{c.locator}</span>
                    <p>{c.text}</p>
                  </div>
                ))}
              </>
            )}
            {panel === "viva" &&
              (data.viva.length === 0 ? (
                <Empty title="No viva for this submission" />
              ) : (
                data.viva.map((t) => (
                  <div key={t.sequence} className="chunk">
                    <span className="chunk-loc">
                      {t.speaker === "student" ? "Student" : "Examiner"}
                    </span>
                    <p>{t.content}</p>
                  </div>
                ))
              ))}
          </div>
        </aside>
      </div>
    </>
  );
}
