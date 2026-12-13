import { useState, type ChangeEvent } from "react";
import { api, ApiError } from "../api";
import { Badge, Card, ErrorNote, PageHeader } from "../components/ui";
import { useApi } from "../hooks";
import { linksCsv, type SetupLink } from "../rosterCsv";

export interface RosterRow {
  line: number;
  email: string;
  name: string;
  role: string;
  courses: string[];
  roll_number: string;
  action: "create" | "update" | "unchanged" | "error";
  errors: string[];
  notes: string[];
}

export interface RosterPlan {
  summary: {
    rows: number;
    create: number;
    update: number;
    unchanged: number;
    error: number;
  };
  rows: RosterRow[];
}

interface Member {
  id: string;
  name: string;
  email: string;
  role: string;
  account: "active" | "setup_pending";
  // "institution": this institution allows only its own sign-in for them.
  sign_in?: "institution" | "any";
}

interface SignInPolicy {
  sso_only: boolean;
  in_effect: boolean;
  covered_domains: string[];
  providers: { name: string; domains: string[] }[];
}

export const INSTITUTION_ONLY = "Sign-in: institution account only";

/** Read-only: only the platform operator changes the sign-in policy. */
export function SignInPolicyNote({ refreshKey = 0 }: { refreshKey?: number }) {
  const { data } = useApi<SignInPolicy>(
    `/admin/sign-in-policy?refresh=${refreshKey}`,
  );
  if (!data || data.sso_only !== true) return null;
  if (!data.in_effect)
    return (
      <div className="alert alert-warn">
        Your institution requires sign-in with the institution account, but no
        sign-in provider is enabled right now, so people can use their passwords
        until the platform operator enables one.
      </div>
    );
  return (
    <div className="alert alert-info">
      <strong>{INSTITUTION_ONLY}</strong> for email addresses at{" "}
      {data.covered_domains.join(", ")} (
      {data.providers.map((p) => p.name).join(", ")}). These people can&apos;t
      sign in with a password and don&apos;t get setup links. Only the platform
      operator can change this policy.
    </div>
  );
}

const TEMPLATE =
  "email,name,role,courses,roll_number\n" +
  "isha.kapoor@example.edu,Isha Kapoor,student,SM-401;PGP-2025-A,PGP25A101\n" +
  "farah.khan@example.edu,Prof. Farah Khan,faculty,MR-402,\n";

const ACTION: Record<
  RosterRow["action"],
  { label: string; tone: "good" | "info" | "neutral" | "bad" }
> = {
  create: { label: "New account", tone: "good" },
  update: { label: "Enrol", tone: "info" },
  unchanged: { label: "No change", tone: "neutral" },
  error: { label: "Error", tone: "bad" },
};

function download(name: string, text: string) {
  const url = URL.createObjectURL(new Blob([text], { type: "text/csv" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  URL.revokeObjectURL(url);
}

async function copy(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

function formatDate(iso: string): string {
  return new Date(iso).toLocaleString(undefined, {
    day: "numeric",
    month: "short",
    hour: "numeric",
    minute: "2-digit",
  });
}

export function SetupLinks({
  links,
  title = "Setup links",
}: {
  links: SetupLink[];
  title?: string;
}) {
  const [copied, setCopied] = useState<string | null>(null);
  if (!links.length) return null;
  const doCopy = async (key: string, text: string) => {
    setCopied((await copy(text)) ? key : "failed");
  };
  return (
    <Card
      title={title}
      action={
        <span className="inline-gap">
          <button
            className="btn btn-secondary btn-sm"
            onClick={() => void doCopy("all", linksCsv(links))}
          >
            Copy all
          </button>
          <button
            className="btn btn-secondary btn-sm"
            onClick={() => download("alita-setup-links.csv", linksCsv(links))}
          >
            Download CSV
          </button>
        </span>
      }
    >
      <div className="alert alert-warn">
        These links are shown once. Copy them now and send each person only
        their own link. A link works once and expires on{" "}
        {formatDate(links[0].expires_at)}. You can issue a new link later from
        the list of accounts waiting for setup.
      </div>
      {copied === "failed" && (
        <ErrorNote message="Copying failed in this browser. Use Download CSV instead." />
      )}
      {copied === "all" && (
        <div className="alert alert-good">All links copied as CSV.</div>
      )}
      <table className="table">
        <thead>
          <tr>
            <th>Person</th>
            <th>Setup link</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {links.map((l) => (
            <tr key={l.user_id}>
              <td>
                {l.name} <small className="block muted">{l.email}</small>
              </td>
              <td>
                <input
                  className="mono"
                  readOnly
                  value={l.link}
                  aria-label={`Setup link for ${l.name}`}
                  onFocus={(e) => e.currentTarget.select()}
                />
              </td>
              <td>
                <button
                  className="btn btn-ghost btn-sm"
                  onClick={() => void doCopy(l.user_id, l.link)}
                >
                  {copied === l.user_id ? "Copied" : "Copy"}
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </Card>
  );
}

export function PlanTable({ rows }: { rows: RosterRow[] }) {
  return (
    <table className="table">
      <thead>
        <tr>
          <th>Line</th>
          <th>Person</th>
          <th>Role</th>
          <th>Courses</th>
          <th>Roll number</th>
          <th>What happens</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.line}>
            <td className="muted">{r.line}</td>
            <td>
              {r.name || <span className="muted">No name</span>}
              <small className="block muted">{r.email || "No email"}</small>
            </td>
            <td>{r.role}</td>
            <td>
              {r.courses.join(", ") || <span className="muted">None</span>}
            </td>
            <td>{r.roll_number || <span className="muted">None</span>}</td>
            <td>
              <Badge tone={ACTION[r.action].tone}>
                {ACTION[r.action].label}
              </Badge>
              {r.errors.map((e) => (
                <small key={e} className="block flag-high">
                  {e}
                </small>
              ))}
              {r.notes.map((n) => (
                <small key={n} className="block muted">
                  {n}
                </small>
              ))}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function PendingAccounts({ refreshKey }: { refreshKey: number }) {
  const { data, error } = useApi<Member[]>(
    `/admin/members?refresh=${refreshKey}`,
  );
  const [issued, setIssued] = useState<SetupLink[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const pending = (data ?? []).filter((m) => m.account === "setup_pending");
  const reissue = async (m: Member) => {
    setBusy(m.id);
    setErr(null);
    try {
      const link = await api<SetupLink>(`/admin/members/${m.id}/setup-link`, {
        method: "POST",
      });
      setIssued((prev) => [link, ...prev.filter((l) => l.user_id !== m.id)]);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(null);
    }
  };
  return (
    <>
      <SetupLinks links={issued} title="New setup links" />
      <Card title="Accounts waiting for setup">
        <ErrorNote message={error ?? err} />
        {pending.length ? (
          <table className="table">
            <thead>
              <tr>
                <th>Person</th>
                <th>Role</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {pending.map((m) => (
                <tr key={`${m.id}-${m.role}`}>
                  <td>
                    {m.name} <small className="block muted">{m.email}</small>
                  </td>
                  <td>{m.role}</td>
                  <td className="right">
                    {m.sign_in === "institution" ? (
                      <span className="muted">{INSTITUTION_ONLY}</span>
                    ) : (
                      <button
                        className="btn btn-secondary btn-sm"
                        disabled={busy === m.id}
                        onClick={() => void reissue(m)}
                      >
                        New setup link
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p className="muted">
            Everyone imported so far has set a password or signed in with their
            institution account.
          </p>
        )}
        <p className="fine">
          A new link replaces any earlier one for that person. Links are only
          available for accounts that have never set a password, and not for
          people who must sign in with the institution account.
        </p>
      </Card>
    </>
  );
}

export default function AdminRoster() {
  const [text, setText] = useState("");
  const [fileName, setFileName] = useState<string | null>(null);
  const [plan, setPlan] = useState<RosterPlan | null>(null);
  const [links, setLinks] = useState<SetupLink[]>([]);
  const [done, setDone] = useState<RosterPlan["summary"] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);

  const changeText = (value: string) => {
    setText(value);
    setPlan(null);
    setDone(null);
    setError(null);
  };

  const onFile = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (!file) return;
    if (file.size > 500_000) {
      setError("This file is over 500 KB. Split it into smaller files.");
      return;
    }
    setFileName(file.name);
    changeText(await file.text());
  };

  const check = async () => {
    setBusy(true);
    setError(null);
    try {
      setPlan(
        await api<RosterPlan>("/admin/roster/preview", { body: { csv: text } }),
      );
    } catch (e) {
      setPlan(null);
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const runImport = async () => {
    setBusy(true);
    setError(null);
    try {
      const result = await api<RosterPlan & { setup_links: SetupLink[] }>(
        "/admin/roster/import",
        { body: { csv: text } },
      );
      setLinks(result.setup_links);
      setDone(result.summary);
      setPlan(null);
      setText("");
      setFileName(null);
      setRefreshKey((k) => k + 1);
    } catch (e) {
      setError((e as Error).message);
      if (e instanceof ApiError && e.data && typeof e.data === "object") {
        const detail = (e.data as { detail?: RosterPlan }).detail;
        if (detail && Array.isArray(detail.rows)) setPlan(detail);
      }
    } finally {
      setBusy(false);
    }
  };

  const changes = plan ? plan.summary.create + plan.summary.update : 0;

  return (
    <>
      <PageHeader
        eyebrow="Institution admin"
        title="Import roster"
        subtitle="Add students and faculty from a CSV file, enrol them in courses and sections, and give new people a link to set their password."
      />
      {done && (
        <div className="alert alert-good">
          Import finished: {done.create} new{" "}
          {done.create === 1 ? "account" : "accounts"}, {done.update} updated,{" "}
          {done.unchanged} unchanged.
        </div>
      )}
      <SignInPolicyNote />
      <SetupLinks links={links} />
      <Card
        title="Roster file"
        action={
          <button
            className="btn btn-ghost btn-sm"
            onClick={() => download("alita-roster-template.csv", TEMPLATE)}
          >
            Download template
          </button>
        }
      >
        <p className="muted">
          One person per row. Columns: <span className="mono">email</span>,{" "}
          <span className="mono">name</span>, <span className="mono">role</span>{" "}
          (student or faculty), <span className="mono">courses</span> (course or
          section codes separated by semicolons) and{" "}
          <span className="mono">roll_number</span>. Name is needed only for new
          people. Admin roles are never granted by import.
        </p>
        <label>
          CSV file
          <input type="file" accept=".csv,text/csv" onChange={onFile} />
        </label>
        {fileName && <p className="fine">Loaded {fileName}.</p>}
        <label>
          Or paste the rows here
          <textarea
            className="mono"
            rows={8}
            value={text}
            placeholder={TEMPLATE}
            onChange={(e) => changeText(e.target.value)}
          />
        </label>
        <ErrorNote message={error} />
        <div className="form-actions">
          <button
            className="btn btn-secondary"
            disabled={busy || !text.trim()}
            onClick={() => void check()}
          >
            {busy && !plan ? "Checking…" : "Check file"}
          </button>
        </div>
      </Card>
      {plan && (
        <Card title="What this import will do">
          <div className="stat-row">
            <div className="stat-tile">
              <span>New accounts</span>
              <strong>{plan.summary.create}</strong>
            </div>
            <div className="stat-tile">
              <span>Enrolment changes</span>
              <strong>{plan.summary.update}</strong>
            </div>
            <div className="stat-tile">
              <span>No change</span>
              <strong>{plan.summary.unchanged}</strong>
            </div>
            <div className="stat-tile">
              <span>Errors</span>
              <strong>{plan.summary.error}</strong>
            </div>
          </div>
          {plan.summary.error > 0 && (
            <div className="alert alert-bad">
              Nothing will be imported until every row is fixed. Correct the
              rows marked Error, then check the file again.
            </div>
          )}
          <PlanTable rows={plan.rows} />
          <div className="form-actions">
            <button
              className="btn btn-primary"
              disabled={busy || plan.summary.error > 0 || changes === 0}
              onClick={() => void runImport()}
            >
              {changes === 0
                ? "Nothing to import"
                : `Import ${changes} ${changes === 1 ? "person" : "people"}`}
            </button>
          </div>
        </Card>
      )}
      <PendingAccounts refreshKey={refreshKey} />
    </>
  );
}
