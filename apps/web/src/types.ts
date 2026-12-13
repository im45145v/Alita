import type { Accommodation, AppliedAccommodation } from "./accommodations";

export interface Me {
  user: { id: string; email: string; display_name: string };
  institution: { id: string; name: string; slug: string };
  roles: string[];
  role_labels: string[];
  permissions: string[];
  two_step?: { enabled: boolean; required: boolean; password_sign_in: boolean };
}

export interface Course {
  id: string;
  code: string;
  name: string;
  kind: string;
  path: { kind: string; name: string; code: string }[];
}

export interface Criterion {
  id?: string;
  key?: string | null;
  name: string;
  description: string;
  max_marks: number;
  evidence_source: "document" | "viva" | "both";
  descriptors: Record<string, string>;
  /** Programme learning goals this criterion evidences (set by admins). */
  learning_goals?: { id: string; code: string; title: string }[];
}

export interface Rubric {
  id: string;
  version: number;
  status: string;
  template_code: string | null;
  content_hash: string | null;
  published_at: string | null;
  total_marks: number;
  criteria: Criterion[];
}

export interface SubmissionSummary {
  id: string;
  status: string;
  status_label: string;
  current_version: number;
  created_at: string;
  updated_at: string;
}

export interface Assignment {
  id: string;
  title: string;
  kind: string;
  brief: string;
  status: string;
  due_at: string | null;
  viva_required: boolean;
  viva_question_count: number;
  viva_mode?: "video_or_typed" | "video_only";
  course: Course | null;
  created_by: string;
  published_at: string | null;
  viewer?: "student" | "faculty" | "admin";
  rubric?: Rubric | null;
  draft_rubric?: Rubric | null;
  my_submission?: SubmissionSummary | null;
  stats?: {
    enrolled: number;
    submitted: number;
    viva_pending: number;
    to_review: number;
    released: number;
  };
}

export interface Template {
  code: string;
  name: string;
  description: string;
  kinds: string[];
  criteria: Criterion[];
}

export interface Catalog {
  kinds: Record<string, string>;
  templates: Template[];
  /** Criteria faculty can add to any rubric in one click. */
  optional_criteria: Criterion[];
}

export interface Evidence {
  source: "document" | "viva";
  chunk_id?: string;
  locator?: string;
  quote: string;
  turn?: number;
  question?: string;
  specificity?: number;
  label?: string;
}

export interface Recommendation {
  id: string;
  criterion_id: string;
  criterion_name: string;
  evidence_source: string;
  recommended_marks: number;
  max_marks: number;
  level: string;
  confidence: string;
  rationale: string;
  evidence: Evidence[];
}

export interface IntegrityFlag {
  code: string;
  severity: "low" | "medium" | "high";
  message: string;
}

export interface EvaluationRun {
  id: string;
  provider: string;
  model: string;
  total_recommended: number;
  max_total: number;
  summary: string;
  with_viva: boolean;
  created_at: string;
  integrity: {
    risk: "low" | "medium" | "high";
    flags: IntegrityFlag[];
    /** Not signals: for example an accommodation set by course staff. */
    notes?: { code: string; message: string }[];
    disclaimer: string;
    viva?: Record<string, unknown>;
  };
  recommendations: Recommendation[];
}

export interface AnswerAnalysis {
  specificity: number;
  grounding: number;
  word_count: number;
  label: "strong" | "adequate" | "thin";
  flags: string[];
  notes: string[];
}

export interface TurnMediaPublic {
  mode: "video" | "typed" | "seeded" | null;
  stt_engine: string | null;
  stt_model: string | null;
  fallback_reason: string | null;
  recording_url?: string;
  /** Set when the file was deleted under the retention policy. */
  recording_deleted_at?: string;
  recording_deleted_reason?: string;
}

export interface RecordingSignals {
  duration_s: number | null;
  has_audio: boolean | null;
  has_video: boolean | null;
  speech_seconds: number | null;
  peak_dbfs: number | null;
  face_checked: boolean;
  face_visible_ratio: number | null;
  /** Longest stretch with no face, seconds into the clip. */
  face_missing_from_s?: number | null;
  face_missing_to_s?: number | null;
  /** Longest stretch with almost no speech energy. */
  silence_from_s?: number | null;
  silence_to_s?: number | null;
  /** Longest stretch in which the picture barely changes. */
  static_from_s?: number | null;
  static_to_s?: number | null;
  frames_sampled: number;
  multiple_faces_frames: number;
}

export interface TranscriptSegment {
  start: number;
  end: number;
  text: string;
}

export interface TurnMediaMeta {
  mode: string;
  /** The accommodation that applied to this answer, if any. */
  accommodation?: AppliedAccommodation | null;
  content_type?: string;
  size_bytes?: number;
  sha256?: string;
  client_duration_ms?: number;
  duration_s?: number | null;
  probe?: {
    verified: boolean;
    container: string | null;
    video_codec: string | null;
    audio_codec: string | null;
    duration_s: number | null;
    width: number | null;
    height: number | null;
  };
  seconds_since_question?: number;
  answer_delay_s?: number;
  check_code?: string | null;
  check_code_heard?: boolean | null;
  fallback_reason?: string;
  note?: string;
  stt?: {
    engine: string;
    model: string | null;
    where: string;
    language?: string | null;
    segments?: TranscriptSegment[];
  };
  signals?: RecordingSignals;
  flags?: string[];
}

export interface Turn {
  sequence: number;
  speaker: "examiner" | "student";
  content: string;
  created_at: string;
  media?: TurnMediaPublic | null;
  meta?: {
    topic_id?: string;
    difficulty?: string;
    follow_up?: boolean;
    reason?: string;
    analysis?: AnswerAnalysis;
    closing?: boolean;
    media?: TurnMediaMeta;
  };
}

/** The recording notice at viva consent, from the institution's retention
 * policy on the server. recording_days null means recordings are kept. */
export interface RecordingNotice {
  id: string;
  recording_days: number | null;
  what: string;
  who: string;
  how_long: string;
}

/** The part of the notice stored with the student's consent. */
export type AgreedNotice = Pick<
  RecordingNotice,
  "id" | "recording_days" | "how_long"
>;

export interface InterviewMedia {
  consented_at: string | null;
  /** The notice shown when the student consented; null for older consent. */
  agreed_notice?: AgreedNotice | null;
  device_checked: boolean;
  last_device_check?: {
    camera: boolean;
    microphone: boolean;
    mic_level_ok: boolean;
    camera_label?: string | null;
    microphone_label?: string | null;
    resolution?: string | null;
    at: string;
  } | null;
  no_speech_retries?: Record<string, number>;
  /** Queue mode: an uploaded answer waiting for the background worker. */
  processing?: {
    job_id: string;
    question_sequence: number;
    queued_at: string | null;
  } | null;
  /** What became of the last queued answer. */
  answer_outcome?: {
    job_id: string;
    question_sequence: number;
    status:
      "accepted" | "no_speech" | "no_stt" | "missing" | "failed" | "superseded";
    message: string | null;
  } | null;
}

export interface MediaCapabilities {
  stt: {
    available: boolean;
    engine: string | null;
    model: string | null;
    label: string;
  };
  tts: {
    available: boolean;
    engine: string | null;
    voice: string | null;
    label: string;
  };
  max_answer_seconds: number;
  max_video_mb: number;
  answer_processing?: "inline" | "background";
  remote_ai: boolean;
}

export interface Interview {
  id: string;
  state: string;
  max_questions: number;
  questions_asked: number;
  started_at: string;
  completed_at: string | null;
  summary: Record<string, number | string | Record<string, number>> | null;
  media?: InterviewMedia;
  open_question?: {
    sequence: number;
    check_code: string | null;
    opened_at: string;
  } | null;
  turns: Turn[];
  recordings?: {
    deleted_count: number;
    deleted_at: string | null;
    /** Days kept after the result is released; null means kept. */
    retention_days: number | null;
  };
  /** What to show at the consent step now (the institution's policy). */
  recording_notice?: RecordingNotice;
  /** Staff only: answer-level viva signals, computed on the server. */
  review_flags?: VivaFlag[] | null;
  /** Extra time and typed answers for this student, set by course staff. */
  accommodation?: Accommodation;
}

export interface VivaFlag {
  /** The answer turn, or null for a refused clip on an unanswered question. */
  sequence: number | null;
  code: string;
  label: string;
  /** Seconds into the answer's clip the signal points at, when known. */
  offset_s: number | null;
  /** Where the flagged stretch ends, when the signal covers a stretch.
   * Missing on answers analysed before end times were stored. */
  offset_end_s?: number | null;
}

export interface ResultView {
  total_marks: number;
  max_marks: number;
  grade: string;
  breakdown: {
    criterion: string;
    marks: number;
    max_marks: number;
    level: string;
    faculty_note: string;
  }[];
  feedback: string;
  released_at: string;
}

export interface Decision {
  final_marks: number;
  ai_marks: number;
  reason: string;
  reviewer: string;
  created_at: string;
}

export interface ProjectProfile {
  title: string;
  summary: string;
  word_count: number;
  frameworks: { name: string; locator: string; quote: string }[];
  methods: { name: string; locator: string; quote: string }[];
  quantitative_claims: { quote: string; locator: string }[];
  primary_research: boolean;
}

export interface SubmissionDetail extends SubmissionSummary {
  viewer: "student" | "faculty" | "admin";
  assignment: Assignment;
  student: { id: string; name: string };
  note: string;
  documents: {
    id: string;
    filename: string;
    size_bytes: number;
    word_count: number;
    sha256: string;
  }[];
  interview: Interview | null;
  result: ResultView | null;
  /** The student sees what applies; staff also see the note. */
  accommodation?: Accommodation | null;
  profile?: ProjectProfile;
  evaluation?: EvaluationRun | null;
  engine?: { name: string; label: string };
  chunks?: { id: string; locator: string; text: string }[];
  decisions?: Record<string, Decision>;
  history?: {
    id: string;
    total: number;
    max: number;
    with_viva: boolean;
    created_at: string;
    model: string;
  }[];
}

export interface RosterRow {
  student: { id: string; name: string; email: string };
  submission: SubmissionSummary | null;
  ai_total?: number | null;
  max_total?: number | null;
  risk?: string | null;
  with_viva?: boolean;
  final_total?: number | null;
  grade?: string | null;
}

export interface Analytics {
  evaluated: number;
  /** True while the viewer still has calibration items to mark blind here:
   * the AI's averages and score distribution are left out. */
  ai_withheld: boolean;
  ai_withheld_reason: string | null;
  to_mark: number;
  avg_ai_percent: number | null;
  avg_final_percent: number | null;
  criteria: { name: string; avg_percent: number | null; n: number }[];
  risk: Record<string, number>;
  flags: Record<string, number>;
  override_rate: number | null;
  grades: Record<string, number>;
  distribution: { label: string; count: number }[];
}

export interface QueueReason {
  code: string;
  label: string;
  severity: "high" | "medium" | "low";
  message: string;
  target: "viva" | "report";
  turns: number[];
}

export interface QueueRow {
  submission_id: string;
  student: string;
  assignment: { id: string; title: string };
  status: string;
  updated_at: string;
  ai_total: number | null;
  max_total: number | null;
  with_viva: boolean;
  risk: string | null;
  reasons: QueueReason[];
  priority: number;
  viva_flags?: number;
  viva_flag_summary?: { code: string; label: string; count: number }[];
}

export interface ReviewQueue {
  needs_look: QueueRow[];
  ready: QueueRow[];
  waiting_on_student: QueueRow[];
  sort?: "priority" | "viva_flags";
  order: string[];
}

export interface CourseAccommodations {
  course: { id: string; code: string; name: string };
  time_multipliers: number[];
  students: {
    student: { id: string; name: string; email: string };
    accommodation: Accommodation | null;
    /** The viewer is this student; staff never set their own. */
    is_self?: boolean;
  }[];
}
