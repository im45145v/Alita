/** Browser media helpers for the video viva. All processing stays on-device. */

export function mediaSupported(): boolean {
  return (
    typeof navigator !== "undefined" &&
    !!navigator.mediaDevices?.getUserMedia &&
    typeof window !== "undefined" &&
    "MediaRecorder" in window
  );
}

export function describeMediaError(err: unknown): string {
  const name = (err as { name?: string })?.name ?? "";
  if (name === "NotAllowedError" || name === "SecurityError")
    return "Camera or microphone permission was blocked. Allow access in your browser's address bar, then try again.";
  if (name === "NotFoundError" || name === "OverconstrainedError")
    return "No camera or microphone was found on this device.";
  if (name === "NotReadableError")
    return "Your camera or microphone is in use by another app. Close it and try again.";
  return (
    (err as Error)?.message || "Could not start the camera and microphone."
  );
}

export function pickMimeType(): string {
  const options = [
    "video/webm;codecs=vp8,opus",
    "video/webm;codecs=vp9,opus",
    "video/webm",
    "video/mp4",
  ];
  const MR = (window as unknown as { MediaRecorder?: typeof MediaRecorder })
    .MediaRecorder;
  return options.find((t) => MR?.isTypeSupported?.(t)) ?? "";
}

/** Live microphone level (0..1) via Web Audio; returns a stop function. */
export function watchLevel(
  stream: MediaStream,
  onLevel: (level: number) => void,
): () => void {
  const Ctx =
    window.AudioContext ??
    (window as unknown as { webkitAudioContext?: typeof AudioContext })
      .webkitAudioContext;
  if (!Ctx || stream.getAudioTracks().length === 0) return () => undefined;
  const ctx = new Ctx();
  const source = ctx.createMediaStreamSource(stream);
  const analyser = ctx.createAnalyser();
  analyser.fftSize = 1024;
  source.connect(analyser);
  const buf = new Float32Array(analyser.fftSize);
  let raf = 0;
  const tick = () => {
    analyser.getFloatTimeDomainData(buf);
    let sum = 0;
    for (const v of buf) sum += v * v;
    const rms = Math.sqrt(sum / buf.length);
    onLevel(Math.min(1, rms * 6));
    raf = requestAnimationFrame(tick);
  };
  tick();
  return () => {
    cancelAnimationFrame(raf);
    source.disconnect();
    void ctx.close();
  };
}

type SR = {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  processLocally?: boolean;
  onresult:
    | ((e: {
        results: ArrayLike<ArrayLike<{ transcript: string }>> & {
          length: number;
        };
      }) => void)
    | null;
  onerror: ((e: unknown) => void) | null;
  start: () => void;
  stop: () => void;
};
type SRCtor = {
  new (): SR;
  available?: (opts: {
    langs: string[];
    processLocally: boolean;
  }) => Promise<string>;
};

function srCtor(): SRCtor | null {
  const w = window as unknown as {
    SpeechRecognition?: SRCtor;
    webkitSpeechRecognition?: SRCtor;
  };
  return w.SpeechRecognition ?? w.webkitSpeechRecognition ?? null;
}

/**
 * True only when the browser can recognise speech *on this device*.
 * Cloud-backed Web Speech is deliberately not used: it would send the
 * student's voice to a third party.
 */
export async function onDeviceSpeechAvailable(
  lang = "en-US",
): Promise<boolean> {
  const Ctor = srCtor();
  if (!Ctor?.available) return false;
  try {
    return (
      (await Ctor.available({ langs: [lang], processLocally: true })) ===
      "available"
    );
  } catch {
    return false;
  }
}

export function startOnDeviceSpeech(lang = "en-US"): {
  stop: () => string;
} | null {
  const Ctor = srCtor();
  if (!Ctor) return null;
  const rec = new Ctor();
  rec.lang = lang;
  rec.continuous = true;
  rec.interimResults = false;
  rec.processLocally = true;
  let text = "";
  rec.onresult = (e) => {
    const parts: string[] = [];
    for (let i = 0; i < e.results.length; i++)
      parts.push(e.results[i][0].transcript);
    text = parts.join(" ");
  };
  rec.onerror = () => undefined;
  try {
    rec.start();
  } catch {
    return null;
  }
  return {
    stop: () => {
      try {
        rec.stop();
      } catch {
        /* already stopped */
      }
      return text.trim();
    },
  };
}

/** Speak with an on-device browser voice only (never a network voice). */
export function speakLocally(text: string): string | null {
  const synth = window.speechSynthesis;
  if (!synth) return null;
  const voice = synth
    .getVoices()
    .find((v) => v.localService && v.lang.toLowerCase().startsWith("en"));
  if (!voice) return null;
  synth.cancel();
  const u = new SpeechSynthesisUtterance(text);
  u.voice = voice;
  u.rate = 1;
  synth.speak(u);
  return voice.name;
}
