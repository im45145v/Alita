import type { ReactNode } from "react";

export function Badge({
  tone = "neutral",
  children,
}: {
  tone?: "neutral" | "good" | "warn" | "bad" | "info" | "accent";
  children: ReactNode;
}) {
  return <span className={`badge badge-${tone}`}>{children}</span>;
}

const STATUS_TONE: Record<
  string,
  "neutral" | "good" | "warn" | "bad" | "info" | "accent"
> = {
  draft: "neutral",
  published: "good",
  closed: "neutral",
  processing: "info",
  viva_pending: "warn",
  viva_in_progress: "info",
  under_review: "accent",
  released: "good",
};

const STATUS_LABEL: Record<string, string> = {
  draft: "Draft",
  published: "Open",
  closed: "Closed",
  processing: "Processing",
  viva_pending: "Viva pending",
  viva_in_progress: "Viva in progress",
  under_review: "Ready for review",
  released: "Released",
};

export function StatusBadge({ status }: { status: string }) {
  return (
    <Badge tone={STATUS_TONE[status] ?? "neutral"}>
      {STATUS_LABEL[status] ?? status}
    </Badge>
  );
}

export function RiskBadge({ risk }: { risk?: string | null }) {
  if (!risk) return <span className="muted">—</span>;
  const tone = risk === "high" ? "bad" : risk === "medium" ? "warn" : "good";
  return <Badge tone={tone}>{risk} risk</Badge>;
}

export function Card({
  title,
  action,
  children,
  className = "",
}: {
  title?: ReactNode;
  action?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={`card ${className}`}>
      {(title || action) && (
        <header className="card-head">
          {title && <h3>{title}</h3>}
          {action}
        </header>
      )}
      {children}
    </section>
  );
}

export function Stat({
  label,
  value,
  hint,
}: {
  label: string;
  value: ReactNode;
  hint?: string;
}) {
  return (
    <div className="stat">
      <span className="stat-label">{label}</span>
      <strong className="stat-value">{value}</strong>
      {hint && <span className="stat-hint">{hint}</span>}
    </div>
  );
}

export function ScoreBar({
  value,
  max,
  tone,
}: {
  value: number;
  max: number;
  tone?: string;
}) {
  const p = max ? Math.max(0, Math.min(100, (100 * value) / max)) : 0;
  const auto = p >= 75 ? "good" : p >= 55 ? "accent" : p >= 40 ? "warn" : "bad";
  return (
    <div className="scorebar" aria-label={`${value} of ${max}`}>
      <span
        className={`scorebar-fill fill-${tone ?? auto}`}
        style={{ width: `${p}%` }}
      />
    </div>
  );
}

export function Loading({ label = "Loading…" }: { label?: string }) {
  return (
    <div className="loading">
      <span className="spinner" aria-hidden="true" />
      {label}
    </div>
  );
}

export function ErrorNote({ message }: { message: string | null }) {
  if (!message) return null;
  return (
    <div className="alert alert-bad" role="alert">
      {message}
    </div>
  );
}

export function Empty({
  title,
  children,
}: {
  title: string;
  children?: ReactNode;
}) {
  return (
    <div className="empty">
      <strong>{title}</strong>
      {children && <p>{children}</p>}
    </div>
  );
}

export function PageHeader({
  eyebrow,
  title,
  subtitle,
  actions,
}: {
  eyebrow?: ReactNode;
  title: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <header className="page-head">
      <div>
        {eyebrow && <p className="eyebrow">{eyebrow}</p>}
        <h1>{title}</h1>
        {subtitle && <p className="subtitle">{subtitle}</p>}
      </div>
      {actions && <div className="page-actions">{actions}</div>}
    </header>
  );
}

export function AiNotice({ label }: { label?: string }) {
  return (
    <div className="ai-notice">
      <span className="ai-dot" aria-hidden="true" />
      <span>
        <strong>AI recommendation, not a grade.</strong> Faculty review,
        override and release every result.{label ? ` Engine: ${label}.` : ""}
      </span>
    </div>
  );
}
