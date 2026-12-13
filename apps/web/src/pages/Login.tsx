import { useEffect, useState, type FormEvent } from "react";
import { api, ApiError } from "../api";
import TwoStepSetup from "../components/TwoStepSetup";
import { ErrorNote } from "../components/ui";
import {
  NO_SSO,
  SSO_REQUIRED,
  ssoErrorFromHash,
  ssoRequired,
  ssoStartUrl,
} from "../sso";
import { cleanCode, type LoginResult } from "../twoStep";

type Discovery =
  | { available: false }
  | { available: true; provider: string; display_name: string };

const DEMO = [
  {
    role: "Faculty",
    name: "Prof. Ananya Rao",
    email: "ananya.rao@dim.edu",
    note: "Strategic Management",
  },
  {
    role: "Student",
    name: "Aarav Sharma",
    email: "aarav@dim.edu",
    note: "PGP Section A",
  },
  {
    role: "Institution admin",
    name: "Dr. Kavita Nair",
    email: "admin@dim.edu",
    note: "Programme office",
  },
];

export default function Login({ onSignedIn }: { onSignedIn: () => void }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // The institution allows only its own sign-in for this email.
  const [institutionOnly, setInstitutionOnly] = useState(false);
  // After a correct password: type a code, or (admins) set up an app first.
  const [step, setStep] = useState<"password" | "code" | "enrol">("password");
  const [code, setCode] = useState("");
  const [useRecovery, setUseRecovery] = useState(false);

  // Back from an institution sign-in that didn't go through.
  useEffect(() => {
    const message = ssoErrorFromHash(window.location.hash);
    if (!message) return;
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setError(message);
    window.history.replaceState(null, "", "#/");
  }, []);

  const institutionSignIn = async () => {
    if (!email.trim()) {
      setError("Enter your institution email first.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const found = await api<Discovery>("/auth/oidc/discover", {
        body: { email: email.trim() },
      });
      if (!found.available) {
        setError(NO_SSO);
        setBusy(false);
        return;
      }
      window.location.assign(ssoStartUrl(found.provider, email));
    } catch (err) {
      setError((err as Error).message);
      setBusy(false);
    }
  };

  const submit = async (
    event?: FormEvent,
    override?: { email: string; password: string },
  ) => {
    event?.preventDefault();
    setBusy(true);
    setError(null);
    setInstitutionOnly(false);
    try {
      const result = await api<LoginResult>("/auth/login", {
        body: override ?? { email, password },
      });
      if (result.ok) onSignedIn();
      else {
        setPassword("");
        setCode("");
        setUseRecovery(false);
        setStep(result.next === "mfa_code" ? "code" : "enrol");
      }
    } catch (err) {
      if (err instanceof ApiError && ssoRequired(err.status, err.data)) {
        setInstitutionOnly(true);
        setError(SSO_REQUIRED);
      } else {
        setError((err as Error).message);
      }
    } finally {
      setBusy(false);
    }
  };

  const verify = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api("/auth/mfa/verify", {
        body: useRecovery ? { recovery_code: code } : { code },
      });
      onSignedIn();
    } catch (err) {
      setError((err as Error).message);
      setCode("");
    } finally {
      setBusy(false);
    }
  };

  const startAgain = () => {
    setStep("password");
    setCode("");
    setError(null);
  };

  let panel;
  if (step === "code") {
    panel = (
      <form className="login-card" onSubmit={verify}>
        <h2>Two-step sign-in</h2>
        <p className="muted">
          {useRecovery
            ? "Enter one of your recovery codes. Each one works once."
            : "Enter the 6-digit code from your authenticator app."}
        </p>
        <label>
          {useRecovery ? "Recovery code" : "Code"}
          <input
            autoFocus
            inputMode={useRecovery ? "text" : "numeric"}
            autoComplete="one-time-code"
            value={code}
            onChange={(e) =>
              setCode(useRecovery ? e.target.value : cleanCode(e.target.value))
            }
            required
          />
        </label>
        <ErrorNote message={error} />
        <button className="btn btn-primary btn-block" disabled={busy}>
          {busy ? "Checking…" : "Verify"}
        </button>
        <button
          type="button"
          className="btn btn-ghost btn-block"
          onClick={() => {
            setUseRecovery(!useRecovery);
            setCode("");
            setError(null);
          }}
        >
          {useRecovery
            ? "Use a code from the app"
            : "Use a recovery code instead"}
        </button>
        <button
          type="button"
          className="btn btn-ghost btn-block"
          onClick={startAgain}
        >
          Start again
        </button>
      </form>
    );
  } else if (step === "enrol") {
    panel = (
      <div className="login-card">
        <h2>Set up two-step sign-in</h2>
        <p className="muted">
          Your role can see your whole institution, so Alita asks for a code
          from an authenticator app as well as your password. Set it up now to
          continue.
        </p>
        <TwoStepSetup onFinished={() => onSignedIn()} />
        <button
          type="button"
          className="btn btn-ghost btn-block"
          onClick={startAgain}
        >
          Cancel
        </button>
      </div>
    );
  }

  return (
    <div className="login">
      <section className="login-hero">
        <div className="logo logo-light">
          <span className="logo-mark">A</span>
          <span>
            <strong>ALITA</strong>
            <small>
              Adaptive Learning &amp; Intelligent Teaching Assistant
            </small>
          </span>
        </div>
        <h1>
          Project evaluation plus a recorded video viva, for business schools.
        </h1>
        <p>
          Rubric-aligned recommendations that cite the student&apos;s own work,
          an adaptive on-camera viva that checks who really did the work, and
          faculty who stay in charge of every grade.
        </p>
        <ul className="hero-points">
          <li>
            <strong>Cited, not guessed</strong>
            Every recommended mark links to passages in the submission or viva
            answers.
          </li>
          <li>
            <strong>Video viva, verified ownership</strong>
            Students answer on camera; questions adapt to the report and probe
            thin answers. Faculty replay every answer.
          </li>
          <li>
            <strong>Faculty decide</strong>
            Override with reasons, then release. Everything is audited.
          </li>
        </ul>
      </section>
      <section className="login-panel">
        {panel ?? (
          <form className="login-card" onSubmit={submit}>
            <h2>Sign in</h2>
            <p className="muted">Use your institution account.</p>
            <label>
              Email
              <input
                type="email"
                autoComplete="username"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                required
              />
            </label>
            <label>
              Password
              <input
                type="password"
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
              />
            </label>
            <ErrorNote message={error} />
            <button
              className={`btn ${institutionOnly ? "btn-secondary" : "btn-primary"} btn-block`}
              disabled={busy}
            >
              {busy ? "Signing in…" : "Sign in"}
            </button>
            <button
              className={`btn ${institutionOnly ? "btn-primary" : "btn-secondary"} btn-block`}
              type="button"
              disabled={busy}
              onClick={() => void institutionSignIn()}
            >
              Sign in with your institution
            </button>
            <p className="fine">
              If your institution has single sign-on set up in Alita, enter your
              institution email and use the button above. No password needed.
            </p>
          </form>
        )}
        {step === "password" && (
          <div className="demo-box">
            <p className="eyebrow">Demo institute · password “alita-demo”</p>
            {DEMO.map((d) => (
              <button
                key={d.email}
                className="demo-account"
                type="button"
                disabled={busy}
                onClick={() =>
                  submit(undefined, { email: d.email, password: "alita-demo" })
                }
              >
                <span>
                  <strong>{d.name}</strong>
                  <small>
                    {d.role} · {d.note}
                  </small>
                </span>
                <span aria-hidden="true">→</span>
              </button>
            ))}
            <p className="fine">
              In a local demo the admin signs in with the password alone. In
              production, admins set up two-step sign-in with an authenticator
              app.
            </p>
          </div>
        )}
      </section>
    </div>
  );
}
