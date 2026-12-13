import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, api } from "../api";
import AccommodationNotice from "../components/AccommodationNotice";
import { Badge, ErrorNote, Loading, PageHeader } from "../components/ui";
import { useApi } from "../hooks";
import {
  describeMediaError,
  mediaSupported,
  onDeviceSpeechAvailable,
  pickMimeType,
  speakLocally,
  startOnDeviceSpeech,
  watchLevel,
} from "../media/devices";
import { navigate } from "../router";
import type {
  Interview,
  MediaCapabilities,
  RecordingNotice,
  SubmissionDetail,
  Turn,
} from "../types";

type Phase = "setup" | "ready" | "recording" | "uploading";

/** How often to ask whether a queued answer has been processed. */
export const PROCESSING_POLL_MS = 2000;

const FALLBACK_REASONS = [
  "My camera is not working",
  "My microphone is not working",
  "My browser blocks recording",
  "Accessibility need",
];

function clock(sec: number): string {
  const s = Math.max(0, Math.floor(sec));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

function Meter({ level }: { level: number }) {
  return (
    <div className="meter" aria-label="Microphone level">
      <span style={{ width: `${Math.round(level * 100)}%` }} />
    </div>
  );
}

/** The per-question random code the student says aloud at the start of the
 * recording. A clip recorded before the question appeared cannot contain it. */
export function CheckCode({ code }: { code: string | null }) {
  if (!code) return null;
  return (
    <div className="check-code" data-testid="check-code">
      Start your answer by saying your check code:{" "}
      <strong>{code.split("").join(" ")}</strong>
    </div>
  );
}

/** What is recorded, who can watch it and how long it is kept. The words
 * come from the server, for the student's own institution. */
export function RecordingNoticeText({
  notice,
}: {
  notice: RecordingNotice | undefined;
}) {
  if (!notice)
    return <small className="muted">Loading the recording notice…</small>;
  return (
    <ul className="recording-notice" data-testid="recording-notice">
      <li>{notice.what}</li>
      <li>{notice.who}</li>
      <li>
        <strong>{notice.how_long}</strong>
      </li>
    </ul>
  );
}

export default function VideoViva({ submissionId }: { submissionId: string }) {
  const { data: sub } = useApi<SubmissionDetail>(
    `/submissions/${submissionId}`,
  );
  const [caps, setCaps] = useState<MediaCapabilities | null>(null);
  const [interview, setInterview] = useState<Interview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [phase, setPhase] = useState<Phase>("setup");
  const [stream, setStream] = useState<MediaStream | null>(null);
  const [deviceError, setDeviceError] = useState<string | null>(null);
  const [level, setLevel] = useState(0);
  const [micOk, setMicOk] = useState(false);
  const [testing, setTesting] = useState(false);
  // The id of the recording notice the student ticked consent for. Consent
  // only counts for the notice on screen now: a poll or a reload after a
  // policy change that brings a different notice clears the tick.
  const [consentFor, setConsentFor] = useState<string | null>(null);
  const [elapsed, setElapsed] = useState(0);
  const [voiceOn, setVoiceOn] = useState(true);
  const [voiceLabel, setVoiceLabel] = useState<string | null>(null);
  const [browserStt, setBrowserStt] = useState(false);
  const [fallbackOpen, setFallbackOpen] = useState(false);
  const [typed, setTyped] = useState("");
  const [reason, setReason] = useState(FALLBACK_REASONS[0]);
  const videoRef = useRef<HTMLVideoElement>(null);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const startedRef = useRef(0);
  const speechRef = useRef<{ stop: () => string } | null>(null);
  const peakRef = useRef(0);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const spokenRef = useRef<number | null>(null);

  useEffect(() => {
    api<Interview>(`/submissions/${submissionId}/interview`, { method: "POST" })
      .then(setInterview)
      .catch((err: Error) => setError(err.message));
    api<MediaCapabilities>("/media/capabilities")
      .then(setCaps)
      .catch(() => setCaps(null));
  }, [submissionId]);

  useEffect(() => {
    if (caps && !caps.stt.available)
      void onDeviceSpeechAvailable().then(setBrowserStt);
  }, [caps]);

  // Self-view + live level meter.
  useEffect(() => {
    if (!stream) return;
    if (videoRef.current) {
      videoRef.current.srcObject = stream;
      void videoRef.current.play?.().catch(() => undefined);
    }
    return watchLevel(stream, (l) => {
      setLevel(l);
      peakRef.current = Math.max(peakRef.current, l);
    });
  }, [stream, phase]);

  // Release the camera when leaving the page.
  useEffect(
    () => () => {
      stream?.getTracks().forEach((t) => t.stop());
      audioRef.current?.pause();
      window.speechSynthesis?.cancel();
    },
    [stream],
  );

  const done = interview?.state === "completed";
  useEffect(() => {
    if (done) stream?.getTracks().forEach((t) => t.stop());
  }, [done, stream]);

  const noticeId = interview?.recording_notice?.id ?? null;
  const consent = consentFor !== null && consentFor === noticeId;
  const turns = interview?.turns ?? [];
  const last = turns[turns.length - 1];
  const interviewId = interview?.id ?? null;
  // Queue mode: the last answer is with the background worker. The question
  // stays on hold until it is processed; then the next one (or a request to
  // record again) arrives.
  const processingJob = interview?.media?.processing?.job_id ?? null;
  const question: Turn | null =
    interview?.state === "in_progress" &&
    last?.speaker === "examiner" &&
    !processingJob
      ? last
      : null;

  useEffect(() => {
    if (!interviewId || !processingJob) return;
    let cancelled = false;
    const id = window.setInterval(() => {
      api<Interview>(`/interviews/${interviewId}`)
        .then((next) => {
          if (cancelled) return;
          setInterview(next);
          if (next.media?.processing) return;
          const outcome = next.media?.answer_outcome;
          if (
            outcome &&
            outcome.job_id === processingJob &&
            outcome.status !== "accepted" &&
            outcome.message
          ) {
            setError(outcome.message);
            if (outcome.status === "no_stt") setFallbackOpen(true);
          } else {
            setError(null);
          }
        })
        .catch(() => undefined); // keep polling through a network blip
    }, PROCESSING_POLL_MS);
    return () => {
      cancelled = true;
      window.clearInterval(id);
    };
  }, [interviewId, processingJob]);

  const speak = useCallback(
    (turn: Turn) => {
      if (!interview) return;
      audioRef.current?.pause();
      if (caps?.tts.available) {
        const audio = new Audio(
          `/api/v1/interviews/${interview.id}/turns/${turn.sequence}/speech`,
        );
        audioRef.current = audio;
        void audio.play().catch(() => undefined);
        setVoiceLabel(caps.tts.label);
      } else {
        const name = speakLocally(turn.content);
        setVoiceLabel(name ? `${name} · on-device browser voice` : null);
      }
    },
    [caps, interview],
  );

  // Examiner reads each new question aloud (local voice only).
  useEffect(() => {
    if (phase === "setup" || !question || !voiceOn) return;
    if (spokenRef.current === question.sequence) return;
    spokenRef.current = question.sequence;
    speak(question);
  }, [phase, question, voiceOn, speak]);

  // The server's answer limit for this student: extra time set by course
  // staff is applied (and enforced) on the server.
  const answerLimit =
    interview?.accommodation?.max_answer_seconds ??
    caps?.max_answer_seconds ??
    null;
  const typedAllowed = Boolean(interview?.accommodation?.typed_allowed);

  // Recording timer + hard stop at the time limit.
  useEffect(() => {
    if (phase !== "recording") return;
    const id = window.setInterval(() => {
      const sec = (Date.now() - startedRef.current) / 1000;
      setElapsed(sec);
      if (answerLimit && sec >= answerLimit) recorderRef.current?.stop();
    }, 250);
    return () => window.clearInterval(id);
  }, [phase, answerLimit]);

  useEffect(() => {
    if (phase !== "recording") return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [phase]);

  const enableDevices = async () => {
    setDeviceError(null);
    if (!mediaSupported()) {
      setDeviceError(
        "This browser cannot record video here. Use a recent Chrome, Edge, Firefox or Safari on https or localhost.",
      );
      return;
    }
    try {
      const s = await navigator.mediaDevices.getUserMedia({
        video: {
          width: { ideal: 640 },
          height: { ideal: 480 },
          facingMode: "user",
        },
        audio: { echoCancellation: true, noiseSuppression: true },
      });
      setStream(s);
    } catch (err) {
      setDeviceError(describeMediaError(err));
    }
  };

  const runMicTest = () => {
    peakRef.current = 0;
    setTesting(true);
    window.setTimeout(() => {
      setTesting(false);
      setMicOk(peakRef.current > 0.06);
      if (peakRef.current <= 0.06)
        setDeviceError(
          "We couldn't hear you. Check the microphone is unmuted and speak a little louder.",
        );
      else setDeviceError(null);
    }, 4000);
  };

  const cameraOk =
    !!stream && stream.getVideoTracks().some((t) => t.readyState === "live");
  const micTrack = !!stream && stream.getAudioTracks().length > 0;

  const confirmSetup = async () => {
    if (!interview || !stream) return;
    const v = stream.getVideoTracks()[0];
    const a = stream.getAudioTracks()[0];
    const settings = v?.getSettings?.() ?? {};
    try {
      setInterview(
        await api<Interview>(`/interviews/${interview.id}/device-check`, {
          body: {
            camera: cameraOk,
            microphone: micTrack,
            mic_level_ok: micOk,
            consent,
            notice_id: consentFor,
            camera_label: v?.label?.slice(0, 200) || null,
            microphone_label: a?.label?.slice(0, 200) || null,
            resolution:
              settings.width && settings.height
                ? `${settings.width}x${settings.height}`
                : null,
            user_agent: navigator.userAgent.slice(0, 300),
          },
        }),
      );
      setError(null);
      setPhase("ready");
    } catch (err) {
      setError((err as Error).message);
      // The institution changed its recording notice since this page
      // loaded: take the old one off screen (which also disables the
      // consent box), load the new one and ask for consent again.
      if (err instanceof ApiError && err.status === 409) {
        setConsentFor(null);
        setInterview((cur) => cur && { ...cur, recording_notice: undefined });
        api<Interview>(`/interviews/${interview.id}`)
          .then(setInterview)
          .catch((loadErr: Error) =>
            setError(
              `${(err as Error).message} The new notice could not be loaded (${loadErr.message}). Reload the page to try again.`,
            ),
          );
      }
    }
  };

  const upload = async (blob: Blob, durationMs: number, clientText: string) => {
    if (!interview || !question) return;
    setPhase("uploading");
    const form = new FormData();
    const type = blob.type.split(";")[0] || "video/webm";
    form.append(
      "video",
      blob,
      type === "video/mp4" ? "answer.mp4" : "answer.webm",
    );
    form.append("question_sequence", String(question.sequence));
    form.append("duration_ms", String(Math.round(durationMs)));
    if (clientText) {
      form.append("client_transcript", clientText);
      form.append("client_stt", "web-speech-on-device");
    }
    try {
      setInterview(
        await api<Interview>(`/interviews/${interview.id}/video-answers`, {
          form,
        }),
      );
      setError(null);
    } catch (err) {
      setError((err as Error).message);
      if (
        err instanceof ApiError &&
        err.status === 422 &&
        !caps?.stt.available &&
        !browserStt
      )
        setFallbackOpen(true);
    } finally {
      setPhase("ready");
    }
  };

  const startRecording = () => {
    if (!stream) return;
    audioRef.current?.pause();
    window.speechSynthesis?.cancel();
    const mimeType = pickMimeType();
    const rec = new MediaRecorder(stream, mimeType ? { mimeType } : undefined);
    chunksRef.current = [];
    rec.ondataavailable = (e) => {
      if (e.data.size) chunksRef.current.push(e.data);
    };
    rec.onstop = () => {
      const duration = Date.now() - startedRef.current;
      const text = speechRef.current?.stop() ?? "";
      speechRef.current = null;
      const blob = new Blob(chunksRef.current, {
        type: rec.mimeType || mimeType || "video/webm",
      });
      void upload(blob, duration, text);
    };
    recorderRef.current = rec;
    startedRef.current = Date.now();
    setElapsed(0);
    setError(null);
    if (!caps?.stt.available && browserStt)
      speechRef.current = startOnDeviceSpeech();
    rec.start(1000);
    setPhase("recording");
  };

  const stopRecording = () => {
    if (recorderRef.current?.state === "recording") recorderRef.current.stop();
  };

  const sendTyped = async () => {
    if (!interview || !typed.trim()) return;
    setPhase("uploading");
    try {
      setInterview(
        await api<Interview>(`/interviews/${interview.id}/answers`, {
          body: {
            content: typed,
            // With a typed-answers accommodation no reason is needed.
            ...(typedAllowed ? {} : { fallback_reason: reason }),
            question_sequence: interview.open_question?.sequence,
          },
        }),
      );
      setTyped("");
      setError(null);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setPhase(phase === "setup" ? "setup" : "ready");
    }
  };

  if (error && !interview) return <ErrorNote message={error} />;
  if (!interview)
    return <Loading label="Preparing your video viva from your submission…" />;

  const answered = turns.filter((t) => t.speaker === "student");
  const qNum = Math.min(interview.questions_asked, interview.max_questions);
  const sttLabel = caps?.stt.available
    ? caps.stt.label
    : browserStt
      ? "Browser speech recognition · on this device"
      : "No speech-to-text available — use the typed option";
  const limit = answerLimit ?? 180;

  const code = interview.open_question?.check_code ?? null;
  const spokenCode = code ? code.split("").join(" ") : "";
  const videoOnly = sub?.assignment.viva_mode === "video_only";
  const typedFallback = done ? null : typedAllowed ? (
    <details
      className="fallback"
      open={fallbackOpen}
      onToggle={(e) => setFallbackOpen((e.target as HTMLDetailsElement).open)}
    >
      <summary>Type this answer instead</summary>
      <p className="muted" data-testid="typed-accommodation-note">
        Your course staff have allowed you to type your answers. You do not need
        to give a reason.
      </p>
      <textarea
        rows={4}
        value={typed}
        onChange={(e) => setTyped(e.target.value)}
        placeholder="Type your answer to the current question…"
        aria-label="Typed answer"
      />
      <button
        className="btn btn-secondary"
        disabled={!typed.trim() || phase === "uploading" || !question}
        onClick={() => void sendTyped()}
      >
        Submit typed answer
      </button>
    </details>
  ) : videoOnly ? (
    <p className="muted fallback" data-testid="video-only-note">
      This assessment requires recorded video answers. If your camera or
      microphone cannot work, contact your faculty before continuing.
    </p>
  ) : (
    <details
      className="fallback"
      open={fallbackOpen}
      onToggle={(e) => setFallbackOpen((e.target as HTMLDetailsElement).open)}
    >
      <summary>
        Camera or microphone not working? Type this answer instead
      </summary>
      <p className="muted">
        Typed answers are clearly marked for your faculty, who may ask for a
        live follow-up. Use this only if recording genuinely fails.
      </p>
      <label>
        Reason
        <select value={reason} onChange={(e) => setReason(e.target.value)}>
          {FALLBACK_REASONS.map((r) => (
            <option key={r}>{r}</option>
          ))}
        </select>
      </label>
      <textarea
        rows={4}
        value={typed}
        onChange={(e) => setTyped(e.target.value)}
        placeholder="Type your answer to the current question…"
        aria-label="Typed answer"
      />
      <button
        className="btn btn-secondary"
        disabled={!typed.trim() || phase === "uploading" || !question}
        onClick={() => void sendTyped()}
      >
        Submit typed answer
      </button>
    </details>
  );

  return (
    <>
      <PageHeader
        eyebrow={
          <>
            <a href="#/">My projects</a> / {sub?.assignment.title ?? "Viva"}
          </>
        }
        title="Video viva"
        subtitle="An examiner asks about your own submission. Answer on camera, as you would in a live viva — follow-ups adapt to what you say."
        actions={
          <div className="viva-progress">
            <span>
              Question {qNum} of {interview.max_questions}
            </span>
            <div className="scorebar">
              <span
                className="scorebar-fill fill-accent"
                style={{
                  width: `${(100 * interview.questions_asked) / interview.max_questions}%`,
                }}
              />
            </div>
          </div>
        }
      />

      {done ? (
        <div className="viva-done card">
          <div>
            <strong>Viva complete.</strong> You answered {answered.length}{" "}
            questions
            {answered.some((t) => t.media?.mode === "video")
              ? " on camera"
              : ""}
            . Your recordings and transcript are now with your faculty, who will
            review them alongside your submission and release the official
            result. You don&apos;t need to do anything else. Your result will
            appear on the assessment page when it is released.
          </div>
          <button
            className="btn btn-primary"
            onClick={() => navigate(`/assignments/${sub?.assignment.id ?? ""}`)}
          >
            Back to assessment
          </button>
        </div>
      ) : phase === "setup" ? (
        <div className="vv-grid">
          <section className="card vv-setup">
            <h2>Before you start</h2>
            <p className="muted">
              This viva is recorded. It is required and cannot be skipped; if
              you leave, you will resume at the same question.
            </p>
            <AccommodationNotice accommodation={interview.accommodation} />
            <ol className="checklist">
              <li className={stream ? "ok" : ""}>
                <span className="tick">{stream ? "✓" : "1"}</span>
                <div>
                  <strong>Allow camera and microphone</strong>
                  {!stream && (
                    <button
                      className="btn btn-primary btn-sm"
                      onClick={() => void enableDevices()}
                    >
                      Turn on camera &amp; mic
                    </button>
                  )}
                  {stream && (
                    <small className="muted">
                      {stream.getVideoTracks()[0]?.label || "Camera"} ·{" "}
                      {stream.getAudioTracks()[0]?.label || "Microphone"}
                    </small>
                  )}
                </div>
              </li>
              <li className={cameraOk ? "ok" : ""}>
                <span className="tick">{cameraOk ? "✓" : "2"}</span>
                <div>
                  <strong>Check you are clearly visible</strong>
                  <small className="muted">
                    Face the camera, good light in front of you, nothing
                    covering your face.
                  </small>
                </div>
              </li>
              <li className={micOk ? "ok" : ""}>
                <span className="tick">{micOk ? "✓" : "3"}</span>
                <div>
                  <strong>Microphone test</strong>
                  <small className="muted">
                    Press test and say: “My name is … and I am ready for my
                    viva.”
                  </small>
                  <div className="row">
                    <Meter level={level} />
                    <button
                      className="btn btn-secondary btn-sm"
                      disabled={!stream || testing}
                      onClick={runMicTest}
                    >
                      {testing
                        ? "Listening…"
                        : micOk
                          ? "Test again"
                          : "Test microphone"}
                    </button>
                  </div>
                </div>
              </li>
              <li className={consent ? "ok" : ""}>
                <span className="tick">{consent ? "✓" : "4"}</span>
                <div>
                  <strong>Recording notice</strong>
                  <RecordingNoticeText notice={interview?.recording_notice} />
                  <label className="consent">
                    <input
                      type="checkbox"
                      checked={consent}
                      disabled={!noticeId}
                      onChange={(e) =>
                        setConsentFor(e.target.checked ? noticeId : null)
                      }
                    />
                    <span>
                      I have read this notice and consent to my answers being
                      recorded on video and transcribed.
                    </span>
                  </label>
                </div>
              </li>
            </ol>
            {processingJob && (
              <p className="muted" data-testid="processing-answer">
                Processing your last answer. You can continue when it is ready.
              </p>
            )}
            <ErrorNote message={deviceError ?? error} />
            <button
              className="btn btn-primary"
              disabled={!cameraOk || !micOk || !consent}
              onClick={() => void confirmSetup()}
            >
              Start my viva
            </button>
            <div className="engine-note">
              <Badge tone="neutral">Speech-to-text</Badge> {sttLabel}
              <br />
              <Badge tone="neutral">Examiner voice</Badge>{" "}
              {caps?.tts.available
                ? caps.tts.label
                : "On-screen questions (no server voice installed)"}
              <br />
              <small className="muted">
                No paid or third-party AI service receives your video or voice.
              </small>
            </div>
            {typedFallback}
          </section>
          <section className="vv-camera">
            <div className={`selfview ${stream ? "" : "off"}`}>
              <video
                ref={videoRef}
                muted
                playsInline
                autoPlay
                data-testid="self-view"
              />
              {!stream && <span className="selfview-empty">Camera off</span>}
              {stream && (
                <span className="selfview-tag">Self-view · not recording</span>
              )}
            </div>
          </section>
        </div>
      ) : (
        <div className="vv-grid">
          <section className="vv-stage">
            {question && (
              <div className="card vv-question">
                <div className="vv-q-head">
                  <span className="examiner-avatar" aria-hidden>
                    A
                  </span>
                  <div>
                    <strong>ALITA examiner</strong>
                    <small className="muted">
                      Question {qNum} of {interview.max_questions}
                    </small>
                  </div>
                  <button
                    className="btn btn-sm btn-ghost"
                    onClick={() =>
                      voiceOn
                        ? (audioRef.current?.pause(), setVoiceOn(false))
                        : (setVoiceOn(true), speak(question))
                    }
                  >
                    {voiceOn ? "🔊 Voice on" : "🔈 Voice off"}
                  </button>
                  {voiceOn && (
                    <button
                      className="btn btn-sm btn-ghost"
                      onClick={() => speak(question)}
                    >
                      Replay
                    </button>
                  )}
                </div>
                <p className="vv-q-text" data-testid="viva-question">
                  {question.content}
                </p>
                <CheckCode code={code} />
                {voiceOn && voiceLabel && (
                  <small className="muted">Read aloud by {voiceLabel}</small>
                )}
              </div>
            )}
            <div className="vv-controls card">
              {phase === "recording" ? (
                <>
                  <div className="vv-timer">
                    <span className="rec-dot" /> Recording · {clock(elapsed)} /{" "}
                    {clock(limit)}
                  </div>
                  <button className="btn btn-danger" onClick={stopRecording}>
                    Finish answer
                  </button>
                </>
              ) : phase === "uploading" ? (
                <div className="vv-timer">
                  <span className="spinner" />{" "}
                  {caps?.answer_processing === "background"
                    ? "Uploading your answer…"
                    : caps?.stt.available
                      ? `Uploading and transcribing locally (${caps.stt.engine} ${caps.stt.model})…`
                      : "Uploading your answer…"}
                </div>
              ) : processingJob ? (
                <div className="vv-timer" data-testid="processing-answer">
                  <span className="spinner" /> Processing your answer. Your next
                  question will appear here when it is ready. Keep this page
                  open.
                </div>
              ) : (
                <>
                  <span className="muted">
                    Take a moment to think, then answer in one take (max{" "}
                    {clock(limit)}). You can’t skip questions.
                  </span>
                  <button
                    className="btn btn-primary"
                    disabled={!question || !stream}
                    onClick={startRecording}
                  >
                    ● Record answer
                  </button>
                </>
              )}
              <ErrorNote message={error} />
            </div>
            {answered.length > 0 && (
              <div className="card vv-history">
                <h3>Your answers so far</h3>
                {answered
                  .slice()
                  .reverse()
                  .map((t) => (
                    <div key={t.sequence} className="vv-answer">
                      <div className="row">
                        <Badge
                          tone={t.media?.mode === "video" ? "accent" : "warn"}
                        >
                          {t.media?.mode === "video" ? "Video" : "Typed"}
                        </Badge>
                        {t.media?.stt_engine && (
                          <small className="muted">
                            transcribed by {t.media.stt_engine}
                            {t.media.stt_model ? ` ${t.media.stt_model}` : ""}
                          </small>
                        )}
                      </div>
                      <p>{t.content}</p>
                    </div>
                  ))}
              </div>
            )}
            {typedFallback}
          </section>
          <section className="vv-camera">
            <div className={`selfview ${phase === "recording" ? "live" : ""}`}>
              <video
                ref={videoRef}
                muted
                playsInline
                autoPlay
                data-testid="self-view"
              />
              {phase === "recording" ? (
                <span className="rec-badge">
                  <span className="rec-dot" /> REC {clock(elapsed)}
                </span>
              ) : (
                <span className="selfview-tag">Self-view · not recording</span>
              )}
              {phase === "recording" && code ? (
                <span className="code-badge" data-testid="code-badge">
                  Say: {spokenCode}
                </span>
              ) : null}
            </div>
            <Meter level={level} />
            <div className="engine-note">
              <Badge tone="neutral">Speech-to-text</Badge> {sttLabel}
            </div>
          </section>
        </div>
      )}
    </>
  );
}
