import { useState, type FormEvent } from "react";
import { api } from "../api";
import {
  goalsForCriterion,
  toggleGoal,
  type LearningGoal,
  type MappingAssignment,
} from "../aol";
import {
  Badge,
  Card,
  ErrorNote,
  Loading,
  PageHeader,
  StatusBadge,
} from "../components/ui";
import { useApi } from "../hooks";

function GoalRow({
  goal,
  onChange,
}: {
  goal: LearningGoal;
  onChange: (g: LearningGoal) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [title, setTitle] = useState(goal.title);
  const [description, setDescription] = useState(goal.description);
  const [error, setError] = useState<string | null>(null);
  const patch = async (body: Partial<LearningGoal>) => {
    try {
      onChange(
        await api<LearningGoal>(`/admin/learning-goals/${goal.id}`, {
          method: "PATCH",
          body,
        }),
      );
      setEditing(false);
      setError(null);
    } catch (err) {
      setError((err as Error).message);
    }
  };
  return (
    <tr>
      <td className="mono">
        <strong>{goal.code}</strong>
      </td>
      <td>
        {editing ? (
          <>
            <input
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              aria-label={`Title of ${goal.code}`}
            />
            <textarea
              rows={2}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              aria-label={`Description of ${goal.code}`}
            />
          </>
        ) : (
          <>
            {goal.title}
            {goal.description && (
              <small className="block muted">{goal.description}</small>
            )}
          </>
        )}
        <ErrorNote message={error} />
      </td>
      <td>{goal.mapped_criteria ?? 0}</td>
      <td>
        <Badge tone={goal.active ? "good" : "neutral"}>
          {goal.active ? "Active" : "Retired"}
        </Badge>
      </td>
      <td className="nowrap">
        {editing ? (
          <button
            className="btn btn-primary btn-sm"
            onClick={() => void patch({ title, description })}
          >
            Save
          </button>
        ) : (
          <button
            className="btn btn-ghost btn-sm"
            onClick={() => setEditing(true)}
          >
            Edit
          </button>
        )}
        <button
          className="btn btn-ghost btn-sm"
          onClick={() => void patch({ active: !goal.active })}
        >
          {goal.active ? "Retire" : "Restore"}
        </button>
      </td>
    </tr>
  );
}

function NewGoal({ onCreated }: { onCreated: (g: LearningGoal) => void }) {
  const [code, setCode] = useState("");
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [error, setError] = useState<string | null>(null);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    try {
      onCreated(
        await api<LearningGoal>("/admin/learning-goals", {
          body: { code: code.trim(), title: title.trim(), description },
        }),
      );
      setCode("");
      setTitle("");
      setDescription("");
      setError(null);
    } catch (err) {
      setError((err as Error).message);
    }
  };
  return (
    <form className="aol-controls" onSubmit={(e) => void submit(e)}>
      <label>
        Code
        <input
          value={code}
          onChange={(e) => setCode(e.target.value)}
          placeholder="LG2"
          maxLength={20}
          required
        />
      </label>
      <label className="grow">
        Title
        <input
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          placeholder="Analytical thinking"
          required
        />
      </label>
      <label className="grow">
        Description (optional)
        <input
          value={description}
          onChange={(e) => setDescription(e.target.value)}
          placeholder="Students analyse business problems using data and frameworks."
        />
      </label>
      <button className="btn btn-primary btn-sm">Add goal</button>
      <ErrorNote message={error} />
    </form>
  );
}

export default function AdminLearningGoals() {
  const goals = useApi<LearningGoal[]>("/learning-goals");
  const mapping = useApi<MappingAssignment[]>("/admin/learning-goals/mapping");
  const [error, setError] = useState<string | null>(null);
  if (goals.error || mapping.error)
    return <ErrorNote message={goals.error ?? mapping.error} />;
  if (!goals.data || !mapping.data) return <Loading />;
  const allGoals = goals.data;
  const assignments = mapping.data;

  const setMapped = async (criterionId: string, goalIds: string[]) => {
    try {
      const saved = await api<{ criterion_id: string; goal_ids: string[] }>(
        `/admin/criteria/${criterionId}/learning-goals`,
        { method: "PUT", body: { goal_ids: goalIds } },
      );
      setError(null);
      mapping.setData(
        assignments.map((a) => ({
          ...a,
          rubrics: a.rubrics.map((r) => ({
            ...r,
            criteria: r.criteria.map((c) =>
              c.id === criterionId ? { ...c, goal_ids: saved.goal_ids } : c,
            ),
          })),
        })),
      );
      goals.reload();
    } catch (err) {
      setError((err as Error).message);
    }
  };

  return (
    <>
      <PageHeader
        eyebrow="Institution admin"
        title="Learning goals"
        subtitle="Programme learning goals for accreditation (AACSB, EQUIS, NBA), and which rubric criteria evidence each one."
      />
      <Card title="Goals">
        <NewGoal
          onCreated={(g) =>
            goals.setData(
              [...allGoals, g].sort((a, b) => a.code.localeCompare(b.code)),
            )
          }
        />
        {allGoals.length ? (
          <table className="table">
            <thead>
              <tr>
                <th>Code</th>
                <th>Goal</th>
                <th>Mapped criteria</th>
                <th>Status</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {allGoals.map((g) => (
                <GoalRow
                  key={g.id}
                  goal={g}
                  onChange={(next) =>
                    goals.setData(
                      allGoals.map((x) => (x.id === next.id ? next : x)),
                    )
                  }
                />
              ))}
            </tbody>
          </table>
        ) : (
          <p className="muted">
            No learning goals yet. Add your programme&apos;s goals, for example
            LG1 Business knowledge or LG2 Analytical thinking.
          </p>
        )}
        <p className="fine">
          Retire a goal instead of deleting it: it leaves the report and
          can&apos;t be mapped again until restored, and its history stays
          intact.
        </p>
      </Card>
      <Card title="Map rubric criteria to goals">
        <p className="muted">
          Tick the goals each criterion evidences. This only changes how
          released results are reported: published rubrics, their marks and
          their content hash stay exactly as they are. A new rubric version
          keeps the mapping for criteria whose key and name are unchanged.
        </p>
        <ErrorNote message={error} />
        {!allGoals.some((g) => g.active) && (
          <p className="muted">Add a learning goal first.</p>
        )}
        {assignments.length === 0 && (
          <p className="muted">No assessments yet.</p>
        )}
        {assignments.map((a) => (
          <section key={a.id} className="aol-assignment">
            <h4>
              <Badge tone="info">{a.course.code}</Badge> {a.title}{" "}
              <StatusBadge status={a.status} />{" "}
              <small className="muted">
                {a.released_results} released results
              </small>
            </h4>
            {a.rubrics.map((r) => (
              <div key={r.id}>
                <div className="rubric-meta">
                  <Badge tone={r.status === "published" ? "good" : "neutral"}>
                    Rubric v{r.version} · {r.status}
                  </Badge>
                  {r.content_hash && (
                    <span className="mono muted">
                      #{r.content_hash.slice(0, 12)}
                    </span>
                  )}
                </div>
                <table className="table">
                  <tbody>
                    {r.criteria.map((c) => (
                      <tr key={c.id}>
                        <td>
                          {c.name}{" "}
                          <small className="muted">{c.max_marks} marks</small>
                        </td>
                        <td>
                          <div className="flag-chips">
                            {goalsForCriterion(allGoals, c).map((g) => (
                              <label
                                key={g.id}
                                className="checkbox aol-goal"
                                title={g.title}
                              >
                                <input
                                  type="checkbox"
                                  checked={c.goal_ids.includes(g.id)}
                                  aria-label={`${g.code} for ${c.name} (v${r.version})`}
                                  onChange={() =>
                                    void setMapped(
                                      c.id,
                                      toggleGoal(c.goal_ids, g.id),
                                    )
                                  }
                                />
                                {g.code}
                              </label>
                            ))}
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ))}
          </section>
        ))}
      </Card>
    </>
  );
}
