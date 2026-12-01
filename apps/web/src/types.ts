export interface Me {
  user: { id: string; email: string; display_name: string };
  institution: { id: string; name: string; slug: string };
  roles: string[];
  role_labels: string[];
  permissions: string[];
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

export interface Turn {
  sequence: number;
  speaker: "examiner" | "student";
  content: string;
  created_at: string;
  meta?: {
    topic_id?: string;
    difficulty?: string;
    follow_up?: boolean;
    reason?: string;
    analysis?: AnswerAnalysis;
    closing?: boolean;
  };
}

export interface Interview {
  id: string;
  state: string;
  max_questions: number;
  questions_asked: number;
  started_at: string;
  completed_at: string | null;
  summary: Record<string, number | string | Record<string, number>> | null;
  turns: Turn[];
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
  avg_ai_percent: number | null;
  avg_final_percent: number | null;
  criteria: { name: string; avg_percent: number | null; n: number }[];
  risk: Record<string, number>;
  flags: Record<string, number>;
  override_rate: number | null;
  grades: Record<string, number>;
  distribution: { label: string; count: number }[];
}
