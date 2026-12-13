import { useEffect, useState, type FormEvent } from "react";
import { api } from "../api";
import { ErrorNote, Loading } from "../components/ui";

const MIN_LENGTH = 10;

interface Target {
  email: string;
  display_name: string;
  institution: string;
}

/** First-time password for an account created by roster import. Works
 * without a session; the one-time token comes from the link's fragment. */
export default function SetupPassword({
  token,
  onDone,
}: {
  token: string;
  onDone: () => void;
}) {
  const [target, setTarget] = useState<Target | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [finished, setFinished] = useState(false);

  useEffect(() => {
    let cancelled = false;
    api<Target>("/auth/setup-password/check", { body: { token } })
      .then((t) => !cancelled && setTarget(t))
      .catch((e: Error) => !cancelled && setLoadError(e.message));
    return () => {
      cancelled = true;
    };
  }, [token]);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    if (password.length < MIN_LENGTH) {
      setError(`Use at least ${MIN_LENGTH} characters.`);
      return;
    }
    if (password !== confirm) {
      setError("The two passwords don't match.");
      return;
    }
    setBusy(true);
    try {
      await api("/auth/setup-password", { body: { token, password } });
      setFinished(true);
      // Drop the used token from the address bar and history entry.
      window.history.replaceState(null, "", "#/setup-password/done");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  let body;
  if (finished) {
    body = (
      <>
        <h2>Your password is set</h2>
        <p className="muted">
          Sign in with {target?.email} and the password you just chose.
        </p>
        <button className="btn btn-primary btn-block" onClick={onDone}>
          Go to sign in
        </button>
      </>
    );
  } else if (loadError) {
    body = (
      <>
        <h2>This link can't be used</h2>
        <ErrorNote message={loadError} />
        <button className="btn btn-secondary btn-block" onClick={onDone}>
          Go to sign in
        </button>
      </>
    );
  } else if (!target) {
    body = <Loading label="Checking your link…" />;
  } else {
    body = (
      <>
        <h2>Set up your account</h2>
        <p className="muted">
          Hi {target.display_name}. Choose a password for {target.email} at{" "}
          {target.institution}.
        </p>
        <input
          type="email"
          autoComplete="username"
          value={target.email}
          readOnly
          hidden
        />
        <label>
          New password
          <input
            type="password"
            autoComplete="new-password"
            minLength={MIN_LENGTH}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
          />
        </label>
        <label>
          Confirm password
          <input
            type="password"
            autoComplete="new-password"
            value={confirm}
            onChange={(e) => setConfirm(e.target.value)}
            required
          />
        </label>
        <p className="fine">At least {MIN_LENGTH} characters.</p>
        <ErrorNote message={error} />
        <button className="btn btn-primary btn-block" disabled={busy}>
          {busy ? "Saving…" : "Set password"}
        </button>
      </>
    );
  }

  return (
    <div className="login">
      <section className="login-hero">
        <div className="logo logo-light">
          <span className="logo-mark">A</span>
          <span>
            <strong>ALITA</strong>
            <small>Project assessment and viva</small>
          </span>
        </div>
        <h1>Welcome to Alita.</h1>
        <p>
          Your institution added you. Set a password once, then sign in with
          your email to see your courses and assessments.
        </p>
      </section>
      <section className="login-panel">
        <form className="login-card" onSubmit={submit}>
          {body}
        </form>
      </section>
    </div>
  );
}
