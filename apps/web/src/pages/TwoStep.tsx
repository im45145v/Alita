import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api } from "../api";
import TwoStepSetup, { RecoveryCodes } from "../components/TwoStepSetup";
import { Card, ErrorNote, Loading, PageHeader } from "../components/ui";
import { cleanCode, type Enrolment, type TwoStepStatus } from "../twoStep";

function CodeForm({
  label,
  danger = false,
  onSubmit,
}: {
  label: string;
  danger?: boolean;
  onSubmit: (code: string) => Promise<void>;
}) {
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await onSubmit(code);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setCode("");
      setBusy(false);
    }
  };
  return (
    <form onSubmit={submit}>
      <label>
        Current code from your authenticator app
        <input
          inputMode="numeric"
          autoComplete="one-time-code"
          pattern="[0-9]{6}"
          value={code}
          onChange={(e) => setCode(cleanCode(e.target.value))}
          required
        />
      </label>
      <ErrorNote message={error} />
      <div className="form-actions">
        <button
          className={`btn ${danger ? "btn-danger" : "btn-secondary"}`}
          disabled={busy || code.length !== 6}
        >
          {label}
        </button>
      </div>
    </form>
  );
}

/** Account page: set up, look after or turn off two-step sign-in. */
export default function TwoStep({
  account,
  onChanged,
}: {
  account: string;
  onChanged: () => void;
}) {
  const [status, setStatus] = useState<TwoStepStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [newCodes, setNewCodes] = useState<string[] | null>(null);
  const [moving, setMoving] = useState<Enrolment | null>(null);
  const [proof, setProof] = useState("");
  const [moveError, setMoveError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setStatus(await api<TwoStepStatus>("/auth/mfa"));
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load();
  }, [load]);

  const header = (
    <PageHeader
      eyebrow="Your account"
      title="Two-step sign-in"
      subtitle="After your password, Alita asks for a code from an authenticator app on your phone."
    />
  );
  if (error)
    return (
      <>
        {header}
        <ErrorNote message={error} />
      </>
    );
  if (!status) return <Loading />;

  if (!status.password_sign_in)
    return (
      <>
        {header}
        <Card>
          <p>
            You sign in through your institution. Its sign-in service decides
            whether you need a second step, so there is nothing to set up here.
          </p>
        </Card>
      </>
    );

  const finished = () => {
    setMoving(null);
    void load();
    onChanged();
  };

  const cancelMove = async () => {
    setMoveError(null);
    try {
      await api("/auth/mfa/replace/cancel", { method: "POST" });
      setMoving(null);
      void load();
    } catch (e) {
      setMoveError((e as Error).message);
    }
  };

  if (moving)
    return (
      <>
        {header}
        <Card title="Set up your new phone">
          <p className="muted">
            Your current app keeps working until you enter a code from the new
            one. Finish within 15 minutes or start again.
          </p>
          <ErrorNote message={moveError} />
          <TwoStepSetup
            initial={moving}
            onFinished={finished}
            confirmPath="/auth/mfa/replace/confirm"
            confirmLabel="Switch to the new phone"
            onCancel={() => void cancelMove()}
          />
        </Card>
      </>
    );

  const move = async (event: FormEvent) => {
    event.preventDefault();
    setMoveError(null);
    const value = proof.trim();
    try {
      setMoving(
        await api<Enrolment>("/auth/mfa/replace", {
          body: /^\d{6}$/.test(value)
            ? { code: value }
            : { recovery_code: value },
        }),
      );
    } catch (e) {
      setMoveError((e as Error).message);
    } finally {
      setProof("");
    }
  };

  if (!status.enabled)
    return (
      <>
        {header}
        <Card title="Set up">
          {status.required && (
            <div className="alert alert-warn">
              Required for your role. Your next sign-in with a password will ask
              you to set it up if you have not done it here.
            </div>
          )}
          <TwoStepSetup onFinished={finished} />
        </Card>
      </>
    );

  return (
    <>
      {header}
      <div className="stack">
        <Card title="On">
          <p>
            Each sign-in with your password also asks for a code from your
            authenticator app. You have {status.recovery_codes_left} unused
            recovery {status.recovery_codes_left === 1 ? "code" : "codes"}.
          </p>
        </Card>
        <Card title="Recovery codes">
          {newCodes ? (
            <RecoveryCodes codes={newCodes} account={account} />
          ) : (
            <>
              <p className="muted">
                Lost your codes or used most of them? Make a new set. The old
                ones stop working.
              </p>
              <CodeForm
                label="Make new recovery codes"
                onSubmit={async (code) => {
                  const done = await api<{ recovery_codes: string[] }>(
                    "/auth/mfa/recovery-codes",
                    { body: { code } },
                  );
                  setNewCodes(done.recovery_codes);
                  void load();
                }}
              />
            </>
          )}
        </Card>
        <Card title="Move to a new phone">
          <form onSubmit={move}>
            <p className="muted">
              Prove you have the old app with a current code, or use a recovery
              code if the phone is lost. Then set up the new one. The old app
              keeps working until the new one is confirmed.
            </p>
            {status.moving && (
              <div className="alert alert-warn">
                You started moving to a new phone and did not finish. Your
                current app still works. Start again below, or{" "}
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => void cancelMove()}
                >
                  Cancel the move
                </button>
              </div>
            )}
            <label>
              Code from your app, or a recovery code
              <input
                autoComplete="one-time-code"
                value={proof}
                onChange={(e) => setProof(e.target.value)}
                required
              />
            </label>
            <ErrorNote message={moveError} />
            <div className="form-actions">
              <button className="btn btn-secondary" disabled={!proof.trim()}>
                Set up a new phone
              </button>
            </div>
          </form>
        </Card>
        <Card title="Turn off">
          {status.required ? (
            <p className="muted">Required for your role, so it stays on.</p>
          ) : (
            <CodeForm
              label="Turn off two-step sign-in"
              danger
              onSubmit={async (code) => {
                await api("/auth/mfa/disable", { body: { code } });
                setNewCodes(null);
                void load();
                onChanged();
              }}
            />
          )}
        </Card>
      </div>
    </>
  );
}
