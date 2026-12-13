import { useEffect, useMemo, useState, type FormEvent } from "react";
import { api } from "../api";
import { Badge, Card, ErrorNote, Loading, PageHeader } from "../components/ui";
import { useApi } from "../hooks";
import { navigate } from "../router";
import type { Assignment, Catalog, Course, Criterion } from "../types";

const KIND_TEMPLATE: Record<string, string> = {
  term_project: "mba_term_project",
  capstone: "mba_term_project",
  internship: "mba_sip",
  case_competition: "mba_live_case",
  dissertation: "mba_dissertation",
  other: "mba_term_project",
};

export default function AssignmentNew() {
  const { data: catalog } = useApi<Catalog>("/catalog");
  const { data: courses } = useApi<Course[]>("/courses");
  const [courseId, setCourseId] = useState("");
  const [title, setTitle] = useState("");
  const [kind, setKind] = useState("term_project");
  const [brief, setBrief] = useState("");
  const [due, setDue] = useState(() => {
    const d = new Date(Date.now() + 14 * 86_400_000);
    return d.toISOString().slice(0, 10);
  });
  const [viva, setViva] = useState(true);
  const [vivaMode, setVivaMode] = useState<"video_or_typed" | "video_only">(
    "video_or_typed",
  );
  const [questions, setQuestions] = useState(6);
  const [templateCode, setTemplateCode] = useState("mba_term_project");
  const [criteria, setCriteria] = useState<Criterion[]>([]);
  const [publish, setPublish] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const template = useMemo(
    () => catalog?.templates.find((t) => t.code === templateCode),
    [catalog, templateCode],
  );
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (template) setCriteria(template.criteria.map((c) => ({ ...c })));
  }, [template]);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (!courseId && courses?.length) setCourseId(courses[0].id);
  }, [courses, courseId]);

  const total = criteria.reduce((s, c) => s + (Number(c.max_marks) || 0), 0);
  const update = (i: number, patch: Partial<Criterion>) =>
    setCriteria((cs) => cs.map((c, j) => (j === i ? { ...c, ...patch } : c)));

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const created = await api<Assignment>("/assignments", {
        body: {
          course_id: courseId,
          title,
          kind,
          brief,
          due_at: due ? new Date(`${due}T23:59:00`).toISOString() : null,
          viva_required: viva,
          viva_question_count: questions,
          viva_mode: vivaMode,
          template_code: templateCode,
          criteria: criteria.map((c) => ({
            key: c.key,
            name: c.name,
            description: c.description,
            max_marks: Number(c.max_marks),
            evidence_source: c.evidence_source,
            descriptors: c.descriptors,
          })),
        },
      });
      if (publish)
        await api(`/assignments/${created.id}/publish`, { method: "POST" });
      navigate(`/assignments/${created.id}`);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  if (!catalog || !courses) return <Loading />;

  return (
    <form onSubmit={submit}>
      <PageHeader
        eyebrow="New assessment"
        title="Create a project assessment"
        subtitle="Start from an MBA rubric template, tune the weights, and decide whether a recorded video viva is required."
      />
      <div className="grid-2">
        <Card title="1 · Assessment details">
          <div className="form-grid">
            <label>
              Course
              <select
                value={courseId}
                onChange={(e) => setCourseId(e.target.value)}
                required
              >
                {courses.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.code} — {c.name}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Type
              <select
                value={kind}
                onChange={(e) => {
                  setKind(e.target.value);
                  setTemplateCode(
                    KIND_TEMPLATE[e.target.value] ?? "mba_term_project",
                  );
                }}
              >
                {Object.entries(catalog.kinds).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </select>
            </label>
            <label className="span-2">
              Title
              <input
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="e.g. Term Project: Pricing strategy for a D2C brand"
                required
                minLength={3}
              />
            </label>
            <label className="span-2">
              Brief for students
              <textarea
                rows={5}
                value={brief}
                onChange={(e) => setBrief(e.target.value)}
                placeholder="Deliverables, page limit, what a strong answer looks like…"
              />
            </label>
            <label>
              Due date
              <input
                type="date"
                value={due}
                onChange={(e) => setDue(e.target.value)}
              />
            </label>
            <label>
              Video viva
              <select
                value={viva ? "yes" : "no"}
                onChange={(e) => setViva(e.target.value === "yes")}
              >
                <option value="yes">Required after submission</option>
                <option value="no">Not required</option>
              </select>
            </label>
            {viva && (
              <label>
                Viva questions
                <input
                  type="number"
                  min={3}
                  max={12}
                  value={questions}
                  onChange={(e) => setQuestions(Number(e.target.value))}
                />
              </label>
            )}
            {viva && (
              <label>
                Viva answer format
                <select
                  value={vivaMode}
                  onChange={(e) =>
                    setVivaMode(
                      e.target.value as "video_or_typed" | "video_only",
                    )
                  }
                >
                  <option value="video_or_typed">
                    Allowed if camera fails (flagged to you)
                  </option>
                  <option value="video_only">Not allowed: video only</option>
                </select>
              </label>
            )}
          </div>
        </Card>
        <Card title="2 · Rubric template">
          <div className="template-list">
            {catalog.templates.map((t) => (
              <button
                type="button"
                key={t.code}
                className={`template ${t.code === templateCode ? "selected" : ""}`}
                onClick={() => setTemplateCode(t.code)}
              >
                <strong>{t.name}</strong>
                <small>{t.description}</small>
              </button>
            ))}
          </div>
          <p className="fine">
            Rubrics are versioned. Once published, a version is immutable; edits
            create a new version so every evaluation is traceable to the exact
            rubric used.
          </p>
        </Card>
      </div>
      <Card
        title="3 · Criteria and weights"
        action={
          <Badge tone={total === 100 ? "good" : "warn"}>
            Total {total} marks
          </Badge>
        }
      >
        <div className="criteria-editor">
          {criteria.map((c, i) => (
            <div key={i} className="criterion-edit">
              <div className="criterion-edit-main">
                <input
                  className="criterion-name"
                  value={c.name}
                  onChange={(e) => update(i, { name: e.target.value })}
                  aria-label="Criterion name"
                />
                <textarea
                  rows={2}
                  value={c.description}
                  onChange={(e) => update(i, { description: e.target.value })}
                  aria-label="Criterion description"
                />
              </div>
              <div className="criterion-edit-side">
                <label>
                  Marks
                  <input
                    type="number"
                    min={1}
                    value={c.max_marks}
                    onChange={(e) =>
                      update(i, { max_marks: Number(e.target.value) })
                    }
                  />
                </label>
                <label>
                  Evidence
                  <select
                    value={c.evidence_source}
                    onChange={(e) =>
                      update(i, {
                        evidence_source: e.target
                          .value as Criterion["evidence_source"],
                      })
                    }
                  >
                    <option value="document">Report</option>
                    <option value="viva">Viva</option>
                    <option value="both">Both</option>
                  </select>
                </label>
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  onClick={() =>
                    setCriteria((cs) => cs.filter((_, j) => j !== i))
                  }
                  aria-label={`Remove ${c.name}`}
                >
                  Remove
                </button>
              </div>
            </div>
          ))}
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={() =>
              setCriteria((cs) => [
                ...cs,
                {
                  key: null,
                  name: "New criterion",
                  description: "",
                  max_marks: 10,
                  evidence_source: "document",
                  descriptors: {},
                },
              ])
            }
          >
            + Add criterion
          </button>
          {(catalog.optional_criteria ?? []).map((opt) => (
            <button
              key={opt.key}
              type="button"
              className="btn btn-secondary btn-sm"
              disabled={criteria.some((c) => c.key === opt.key)}
              onClick={() =>
                setCriteria((cs) =>
                  cs.some((c) => c.key === opt.key)
                    ? cs
                    : [...cs, { ...opt, descriptors: { ...opt.descriptors } }],
                )
              }
            >
              + Add {opt.name}
            </button>
          ))}
        </div>
      </Card>
      <ErrorNote message={error} />
      <div className="form-actions">
        <label className="checkbox">
          <input
            type="checkbox"
            checked={publish}
            onChange={(e) => setPublish(e.target.checked)}
          />
          Publish to students now
        </label>
        <button className="btn btn-primary" disabled={busy || !criteria.length}>
          {busy ? "Saving…" : publish ? "Create & publish" : "Save draft"}
        </button>
      </div>
    </form>
  );
}
