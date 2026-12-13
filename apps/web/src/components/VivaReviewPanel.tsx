import { useEffect, useMemo, useRef, useState } from "react";
import { formatDate } from "../format";
import { deletedNote } from "../retention";
import type { Interview, Turn, VivaFlag } from "../types";
import {
  SPEEDS,
  activeSegment,
  answerItems,
  clipState,
  clock,
  flagMoment,
  flagTarget,
  hasTimestamps,
  nextSpeed,
  openQuestion,
  saveSpeed,
  savedSpeed,
  shortcutFor,
  stepAnswer,
  stepFlag,
} from "../vivaReview";
import { Badge, Empty } from "./ui";

const MEDIA_FLAG_LABEL: Record<string, string> = {
  no_speech_detected: "no speech detected",
  face_not_visible: "face not visible",
  no_video_track: "no video track",
  typed_fallback: "typed, not recorded",
  video_static: "picture barely changes (still image?)",
  check_code_not_heard: "check code not heard",
  long_delay_before_answer: "long gap before answering",
  transcript_from_browser: "transcript from student's browser",
};

/** A flag's label, with its moment in the clip only when there is a clip
 * to play (a deleted or failed recording has none). */
function flagText(f: VivaFlag, playable: boolean): string {
  const moment = playable ? flagMoment(f) : "";
  return moment ? `${f.label} ${moment}` : f.label;
}

function MediaBadges({ turn }: { turn: Turn }) {
  const m = turn.meta?.media;
  const sig = m?.signals;
  if (!m) return null;
  const length = m.duration_s ?? sig?.duration_s;
  return (
    <div className="media-badges">
      {m.stt && (
        <Badge tone="neutral">
          STT: {m.stt.engine}
          {m.stt.model ? ` ${m.stt.model}` : ""} ({m.stt.where})
        </Badge>
      )}
      {length != null && (
        <Badge tone="neutral">
          {clock(length)} long{m.probe?.verified ? " · server-checked" : ""}
        </Badge>
      )}
      {m.check_code && m.check_code_heard != null && (
        <Badge tone={m.check_code_heard ? "good" : "warn"}>
          check code {m.check_code.split("").join(" ")}{" "}
          {m.check_code_heard ? "heard" : "not heard"}
        </Badge>
      )}
      {m.seconds_since_question != null && (
        <Badge tone="neutral">
          uploaded {clock(m.seconds_since_question)} after question shown
        </Badge>
      )}
      {sig?.speech_seconds != null && (
        <Badge tone="neutral">
          ~{Math.round(sig.speech_seconds)}s of speech
        </Badge>
      )}
      {sig?.face_checked && sig.face_visible_ratio != null && (
        <Badge tone={sig.face_visible_ratio >= 0.5 ? "good" : "warn"}>
          face visible in {Math.round(sig.face_visible_ratio * 100)}% of frames
        </Badge>
      )}
      {(m.flags ?? []).map((f) => (
        <Badge key={f} tone="bad">
          {MEDIA_FLAG_LABEL[f] ?? f}
        </Badge>
      ))}
    </div>
  );
}

function Analysis({ turn }: { turn: Turn }) {
  const a = turn.meta?.analysis;
  if (!a) return null;
  return (
    <div className="analysis">
      <Badge
        tone={
          a.label === "strong" ? "good" : a.label === "thin" ? "bad" : "neutral"
        }
      >
        {a.label}
      </Badge>
      <span>specificity {a.specificity.toFixed(2)}</span>
      <span>grounding {a.grounding.toFixed(2)}</span>
      <span>{a.word_count} words</span>
      {a.notes.map((n) => (
        <small key={n} className="note">
          {n}
        </small>
      ))}
    </div>
  );
}

function Question({ turn }: { turn: Turn }) {
  return (
    <div id={`turn-${turn.sequence}`} className="turn turn-examiner">
      <div className="turn-head">
        <strong>ALITA examiner</strong>
        {turn.meta?.follow_up && <Badge tone="warn">follow-up probe</Badge>}
        {turn.meta?.difficulty === "challenge" && (
          <Badge tone="accent">escalated</Badge>
        )}
        <span className="muted">#{turn.sequence}</span>
      </div>
      <p>{turn.content}</p>
      {turn.meta?.reason && (
        <small className="muted">Why: {turn.meta.reason}</small>
      )}
    </div>
  );
}

function ClipNote({ turn, failed }: { turn: Turn; failed: boolean }) {
  const state = clipState(turn);
  if (state === "video" && !failed) return null;
  let text: string;
  if (failed)
    text =
      "This recording could not be loaded. The transcript is what the server stored when the answer was processed.";
  else if (state === "deleted")
    text = `${deletedNote(turn.media?.recording_deleted_at ?? "")} The transcript is kept.`;
  else if (state === "missing")
    text =
      "The recording for this answer is not available. Read the transcript instead.";
  else if (state === "typed" && turn.meta?.media?.accommodation?.typed_allowed)
    text =
      "Typed answer, allowed by an accommodation set by course staff. This is not an integrity signal.";
  else if (state === "typed") {
    const reason =
      turn.media?.fallback_reason ?? turn.meta?.media?.fallback_reason;
    text = `Typed answer, no recording.${reason ? ` Reason given: ${reason}.` : ""}`;
  } else if (state === "seeded")
    text =
      "Seeded demo answer with a scripted transcript. There is no recording to watch.";
  else text = "No recording for this answer.";
  return (
    <div
      className={`clip-note clip-note-${failed ? "failed" : state}`}
      data-testid={`clip-note-${turn.sequence}`}
    >
      {text}
    </div>
  );
}

export default function VivaReviewPanel({
  interview,
  focus,
}: {
  interview: Interview;
  /** Open this turn (from a deep link or a cited answer). */
  focus?: { seq: number; nonce: number } | null;
}) {
  const items = useMemo(() => answerItems(interview.turns), [interview.turns]);
  const pending = openQuestion(interview.turns);
  const answers = useMemo(() => items.map((i) => i.answer.sequence), [items]);
  const flags = useMemo(
    () => interview.review_flags ?? [],
    [interview.review_flags],
  );
  const [rate, setRate] = useState(savedSpeed);
  const [current, setCurrent] = useState<number | null>(null);
  const [flagIndex, setFlagIndex] = useState<number | null>(null);
  const [time, setTime] = useState<Record<number, number>>({});
  const [failed, setFailed] = useState<Record<number, boolean>>({});
  const videos = useRef(new Map<number, HTMLVideoElement>());
  const seekOnLoad = useRef(new Map<number, number>());

  // Answers with a clip to play: not typed, seeded, deleted under the
  // retention policy, or failed to load. Playback tools need at least one.
  const playable = new Set(
    items
      .filter(
        (i) => clipState(i.answer) === "video" && !failed[i.answer.sequence],
      )
      .map((i) => i.answer.sequence),
  );
  const anyClip = playable.size > 0;
  const recordings = interview.recordings;

  useEffect(() => {
    for (const v of videos.current.values()) v.playbackRate = rate;
  }, [rate]);

  const select = (seq: number) => {
    setCurrent(seq);
    setTimeout(
      () =>
        document
          .getElementById(`turn-${seq}`)
          ?.scrollIntoView({ behavior: "smooth", block: "start" }),
      30,
    );
  };

  const seek = (seq: number, at: number, play: boolean) => {
    const v = videos.current.get(seq);
    if (!v) return;
    if (v.readyState >= 1) v.currentTime = at;
    else seekOnLoad.current.set(seq, at);
    if (play) void v.play()?.catch(() => undefined);
  };

  const jumpToFlag = (i: number) => {
    const target = flagTarget(flags[i], answers);
    if (!target) return;
    setFlagIndex(i);
    select(target.sequence);
    seek(target.sequence, target.time, true);
  };

  const toggle = () => {
    const seq =
      current ??
      items.find((i) => playable.has(i.answer.sequence))?.answer.sequence;
    if (seq == null) return;
    const v = videos.current.get(seq);
    if (current == null) setCurrent(seq);
    if (!v) return;
    if (v.paused) void v.play()?.catch(() => undefined);
    else v.pause();
  };

  const moveAnswer = (dir: 1 | -1) => {
    const seq = stepAnswer(answers, current, dir);
    if (seq == null) return;
    if (current != null && seq !== current)
      videos.current.get(current)?.pause();
    select(seq);
  };

  const moveFlag = (dir: 1 | -1) => {
    const i = stepFlag(flags, answers, flagIndex, dir);
    if (i != null) jumpToFlag(i);
  };

  const changeRate = (r: number) => setRate(saveSpeed(r));

  // Keyboard shortcuts, read through a ref so the listener sees fresh state.
  const keys = useRef<(e: KeyboardEvent) => void>(() => undefined);
  useEffect(() => {
    keys.current = (e: KeyboardEvent) => {
      const action = shortcutFor(e);
      if (!action) return;
      e.preventDefault();
      if (action.kind === "toggle") toggle();
      else if (action.kind === "answer") moveAnswer(action.dir);
      else if (action.kind === "flag") moveFlag(action.dir);
      else if (anyClip) changeRate(nextSpeed(rate));
    };
  });
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => keys.current(e);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  useEffect(() => {
    if (!focus) return;
    const answer = answers.includes(focus.seq)
      ? focus.seq
      : // A cited question opens the answer that follows it.
        answers.find((s) => s > focus.seq);
    // eslint-disable-next-line react-hooks/set-state-in-effect
    select(answer ?? focus.seq);
    if (answer != null) seek(answer, 0, true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focus?.nonce]);

  const outcome = interview.media?.answer_outcome;
  const lostUpload =
    pending &&
    outcome?.status === "failed" &&
    outcome.question_sequence === pending.sequence;

  return (
    <div className="viva-review" data-testid="viva-review">
      {recordings && recordings.deleted_count > 0 && (
        <div
          className="clip-note clip-note-deleted"
          data-testid="recordings-deleted"
        >
          {recordings.deleted_count === 1
            ? "The recording of 1 answer was"
            : `The recordings of ${recordings.deleted_count} answers were`}{" "}
          deleted
          {recordings.deleted_at
            ? ` on ${formatDate(recordings.deleted_at)}`
            : ""}{" "}
          under the institution's retention policy. Transcripts, analysis and
          flags are kept.
        </div>
      )}
      <div className="flag-nav" data-testid="flag-nav">
        <div className="flag-nav-row">
          <strong>
            {flags.length ? `Viva flags · ${flags.length}` : "No viva flags"}
          </strong>
          {flags.some((f) => flagTarget(f, answers)) && (
            <span className="flag-step">
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => moveFlag(-1)}
              >
                Previous flag
              </button>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => moveFlag(1)}
              >
                Next flag
              </button>
            </span>
          )}
        </div>
        {flags.length > 0 ? (
          <ul className="flag-list">
            {flags.map((f, i) => {
              const target = flagTarget(f, answers);
              return (
                <li key={`${f.sequence}-${f.code}-${i}`}>
                  {target ? (
                    <button
                      type="button"
                      className={`flag-chip ${flagIndex === i ? "active" : ""}`}
                      onClick={() => jumpToFlag(i)}
                      title={
                        !playable.has(target.sequence)
                          ? "Opens the answer. There is no clip to play, so read the transcript"
                          : target.exact
                            ? "Opens the answer at this point in the clip"
                            : "Opens the answer from the start"
                      }
                    >
                      #{f.sequence} ·{" "}
                      {flagText(f, playable.has(target.sequence))}
                    </button>
                  ) : (
                    <span className="flag-chip flag-chip-static">
                      {f.label} · on a question not yet answered
                    </span>
                  )}
                </li>
              );
            })}
          </ul>
        ) : (
          <small className="muted">
            No answer-level signals were measured. Watch any clip you want to
            check.
          </small>
        )}
        <div className="review-tools">
          {anyClip && (
            <div className="speed" role="group" aria-label="Playback speed">
              <span className="muted">Speed</span>
              {SPEEDS.map((sp) => (
                <button
                  key={sp}
                  type="button"
                  aria-pressed={rate === sp}
                  className={rate === sp ? "active" : ""}
                  onClick={() => changeRate(sp)}
                >
                  {sp}x
                </button>
              ))}
            </div>
          )}
          {answers.length > 1 && (
            <span className="flag-step">
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => moveAnswer(-1)}
              >
                Previous answer
              </button>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => moveAnswer(1)}
              >
                Next answer
              </button>
            </span>
          )}
        </div>
        <small className="muted shortcut-hint" data-testid="shortcut-hint">
          {anyClip
            ? "Keys: Space or K to play and pause, J and L for the previous and next answer, F for the next flag (Shift+F for the previous one), S to change speed. Keys do nothing while you type in a field."
            : "Keys: J and L for the previous and next answer, F for the next flag (Shift+F for the previous one). There is no clip to play on this page. Keys do nothing while you type in a field."}
        </small>
      </div>

      {items.map(({ question, answer }) => {
        const state = clipState(answer);
        const url = answer.media?.recording_url;
        const segs = answer.meta?.media?.stt?.segments;
        const timed =
          state === "video" && !failed[answer.sequence] && hasTimestamps(segs);
        const active = timed
          ? activeSegment(segs, time[answer.sequence] ?? -1)
          : -1;
        const own = flags
          .map((f, i) => ({ f, i }))
          .filter(({ f }) => f.sequence === answer.sequence);
        return (
          <section
            key={answer.sequence}
            className={`viva-item ${current === answer.sequence ? "current" : ""}`}
            data-testid={`viva-item-${answer.sequence}`}
          >
            {question && <Question turn={question} />}
            <div id={`turn-${answer.sequence}`} className="turn turn-student">
              <div className="turn-head">
                <strong>Student answer</strong>
                {state === "video" && (
                  <Badge tone="accent">recorded on camera</Badge>
                )}
                <span className="muted">#{answer.sequence}</span>
              </div>
              {own.length > 0 && (
                <div className="flag-chips">
                  {own.map(({ f, i }) => (
                    <button
                      key={`${f.code}-${i}`}
                      type="button"
                      className={`flag-chip ${flagIndex === i ? "active" : ""}`}
                      onClick={() => jumpToFlag(i)}
                    >
                      {flagText(f, playable.has(answer.sequence))}
                    </button>
                  ))}
                </div>
              )}
              <div className="answer-grid">
                <div className="answer-clip">
                  {state === "video" && url && !failed[answer.sequence] && (
                    <video
                      ref={(el) => {
                        if (el) videos.current.set(answer.sequence, el);
                        else videos.current.delete(answer.sequence);
                      }}
                      controls
                      preload="metadata"
                      src={url}
                      data-testid={`recording-${answer.sequence}`}
                      onLoadedMetadata={(e) => {
                        const v = e.currentTarget;
                        v.playbackRate = rate;
                        const at = seekOnLoad.current.get(answer.sequence);
                        if (at != null) {
                          v.currentTime = at;
                          seekOnLoad.current.delete(answer.sequence);
                        }
                      }}
                      onPlay={(e) => {
                        e.currentTarget.playbackRate = rate;
                        setCurrent(answer.sequence);
                        for (const [seq, v] of videos.current)
                          if (seq !== answer.sequence) v.pause();
                      }}
                      onTimeUpdate={(e) => {
                        const t = e.currentTarget.currentTime;
                        if (timed)
                          setTime((m) => ({ ...m, [answer.sequence]: t }));
                      }}
                      onError={() =>
                        setFailed((m) => ({ ...m, [answer.sequence]: true }))
                      }
                    />
                  )}
                  <ClipNote turn={answer} failed={!!failed[answer.sequence]} />
                  <MediaBadges turn={answer} />
                </div>
                <div className="answer-transcript">
                  <small className="muted">
                    {timed ? "Transcript, follows the clip" : "Transcript"}
                  </small>
                  {timed ? (
                    <div className="segments" aria-label="Timed transcript">
                      {segs.map((sg, i) => (
                        <button
                          key={i}
                          type="button"
                          className={`segment ${i === active ? "active" : ""}`}
                          aria-current={i === active ? "true" : undefined}
                          onClick={() => {
                            setCurrent(answer.sequence);
                            seek(answer.sequence, sg.start, true);
                          }}
                        >
                          <time>{clock(sg.start)}</time>
                          {sg.text}
                        </button>
                      ))}
                    </div>
                  ) : (
                    <p>{answer.content}</p>
                  )}
                </div>
              </div>
              <Analysis turn={answer} />
            </div>
          </section>
        );
      })}

      {pending && (
        <section className="viva-item">
          <Question turn={pending} />
          <div className="clip-note">
            {lostUpload
              ? "The last uploaded answer to this question could not be processed. The student has been asked to record it again."
              : "Not answered yet."}
          </div>
        </section>
      )}
      {items.length === 0 && !pending && (
        <Empty title="No answers yet">
          The student has started the viva but has not answered a question.
        </Empty>
      )}
    </div>
  );
}
