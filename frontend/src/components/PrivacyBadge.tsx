/**
 * Steps-only privacy badge, exactly per the blueprint. This is static on purpose:
 * the promise must not depend on a network call succeeding.
 */
const ROWS: { label: string; state: string; kind: "on" | "never" }[] = [
  { label: "Step Counts", state: "ON", kind: "on" },
  { label: "Location / GPS", state: "NEVER REQUESTED", kind: "never" },
  { label: "Heart Rate / Sleep", state: "NEVER REQUESTED", kind: "never" },
];

export default function PrivacyBadge() {
  return (
    <section className="privacy-badge" aria-labelledby="privacy-title">
      <h2 id="privacy-title" className="privacy-title">
        Privacy: steps only
      </h2>
      <ul className="privacy-list">
        {ROWS.map((r) => (
          <li key={r.label} className={`privacy-row privacy-${r.kind}`}>
            <span className="privacy-label">{r.label}</span>
            <span className="privacy-state">
              <span className="privacy-icon" aria-hidden="true">
                {r.kind === "on" ? "✓" : "✕"}
              </span>
              {r.state}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}
