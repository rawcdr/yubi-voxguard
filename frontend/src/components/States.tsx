export function formatUtcTimestamp(iso: string | null | undefined): string {
  if (!iso) {
    return "—";
  }
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return iso;
  }
  return date.toISOString().replace("T", " ").slice(0, 19) + "Z";
}

export function shortUuid(id: string | null | undefined): string {
  if (!id) {
    return "—";
  }
  return id.length > 13 ? `${id.slice(0, 8)}...${id.slice(-4)}` : id;
}

export function LoadingState({ message = "Loading operational data..." }: { message?: string }) {
  return (
    <div className="state-box" role="status" aria-live="polite">
      {message}
    </div>
  );
}

export function EmptyState({
  title,
  detail,
}: {
  title: string;
  detail?: string;
}) {
  return (
    <div className="state-box">
      <strong>{title}</strong>
      {detail ? <p style={{ margin: "6px 0 0" }}>{detail}</p> : null}
    </div>
  );
}

export function ErrorBanner({
  message,
  onRetry,
}: {
  message: string;
  onRetry?: () => void;
}) {
  return (
    <div className="alert-banner alert-error" role="alert">
      <span>{message}</span>
      {onRetry ? (
        <button type="button" className="btn" onClick={onRetry}>
          Retry
        </button>
      ) : null}
    </div>
  );
}
