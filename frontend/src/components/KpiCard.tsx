interface KpiCardProps {
  label: string;
  value: string | number;
  sublabel?: string;
}

export function KpiCard({ label, value, sublabel }: KpiCardProps) {
  return (
    <section className="card kpi-card" aria-label={label}>
      <span className="kpi-label">{label}</span>
      <span className="kpi-value">{value}</span>
      {sublabel ? <span className="kpi-sub">{sublabel}</span> : null}
    </section>
  );
}
