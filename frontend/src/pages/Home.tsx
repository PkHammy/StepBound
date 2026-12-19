import { useCallback, useEffect, useState } from "react";
import type { FormEvent } from "react";
import { Link } from "react-router";
import { api, localToday } from "../api";
import type { LedgerEntry, SyncResult, Wallet } from "../api";

const SHOW_MOCK_TOOLS: boolean =
  import.meta.env.DEV || import.meta.env.VITE_ENABLE_MOCK === "true";

const fmt = new Intl.NumberFormat();

function errText(e: unknown): string {
  return e instanceof Error ? e.message : "Something went wrong.";
}

export default function Home() {
  const [wallet, setWallet] = useState<Wallet | null>(null);
  const [ledger, setLedger] = useState<LedgerEntry[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [syncing, setSyncing] = useState(false);
  const [lastSync, setLastSync] = useState<{ result: SyncResult; source: string } | null>(null);
  const [syncError, setSyncError] = useState<string | null>(null);

  const [mockSteps, setMockSteps] = useState("");
  const [mockBusy, setMockBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const [w, l] = await Promise.all([api.wallet(), api.ledger(14)]);
      setWallet(w);
      setLedger(l);
      setLoadError(null);
    } catch (e) {
      setLoadError(errText(e));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function onSync() {
    setSyncing(true);
    setSyncError(null);
    try {
      const result = await api.sync();
      setLastSync({ result, source: "Step tracker" });
      await load();
    } catch (e) {
      setSyncError(errText(e));
    } finally {
      setSyncing(false);
    }
  }

  async function onMockSync(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const total = Number(mockSteps);
    if (!Number.isInteger(total) || total < 0) {
      setSyncError("Enter a whole number of steps (0 or more).");
      return;
    }
    setMockBusy(true);
    setSyncError(null);
    try {
      const result = await api.mockSync({ day: localToday(), total_steps: total });
      setLastSync({ result, source: "Mock provider" });
      await load();
    } catch (err) {
      setSyncError(errText(err));
    } finally {
      setMockBusy(false);
    }
  }

  return (
    <div className="stack-lg">
      {loadError && (
        <p className="alert alert-error" role="alert">
          {loadError}
        </p>
      )}

      <section aria-labelledby="wallet-title" className="card">
        <h2 id="wallet-title">Wallet</h2>
        <dl className="wallet">
          <div className="wallet-item coins">
            <dt>Coins</dt>
            <dd>{wallet ? fmt.format(wallet.coins) : "…"}</dd>
          </div>
          <div className="wallet-item scrap">
            <dt>Scrap</dt>
            <dd>{wallet ? fmt.format(wallet.scrap) : "…"}</dd>
          </div>
          <div className="wallet-item shards">
            <dt>Boss shards</dt>
            <dd>{wallet ? fmt.format(wallet.boss_shards) : "…"}</dd>
          </div>
        </dl>
      </section>

      <section aria-labelledby="sync-title" className="card stack">
        <h2 id="sync-title">Sync steps</h2>
        <p className="muted small">
          Pulls the last 7 days of step totals from your connected trackers. Re-syncing never
          double-counts. <Link to="/connect">Manage connections</Link>
        </p>
        <button type="button" className="btn btn-primary btn-block" onClick={onSync} disabled={syncing}>
          {syncing ? "Syncing…" : "Sync steps"}
        </button>

        {SHOW_MOCK_TOOLS && (
          <form className="mock-form stack" onSubmit={onMockSync} aria-labelledby="mock-title">
            <h3 id="mock-title" className="small-heading">
              Dev: mock sync for today ({localToday()})
            </h3>
            <div className="field">
              <label htmlFor="mock-steps">Total steps today</label>
              <input
                id="mock-steps"
                type="number"
                inputMode="numeric"
                min={0}
                step={1}
                required
                value={mockSteps}
                onChange={(e) => setMockSteps(e.target.value)}
                placeholder="e.g. 6001"
              />
            </div>
            <button type="submit" className="btn btn-secondary" disabled={mockBusy || mockSteps === ""}>
              {mockBusy ? "Sending…" : "Send mock total"}
            </button>
          </form>
        )}

        <div aria-live="polite">
          {syncError && (
            <p className="alert alert-error" role="alert">
              {syncError}
            </p>
          )}
          {lastSync && !syncError && (
            <div className="sync-result">
              <p className="small-heading">Last sync ({lastSync.source})</p>
              {lastSync.result.delta_steps > 0 ? (
                <p>
                  <strong>+{fmt.format(lastSync.result.delta_steps)}</strong> new steps,{" "}
                  <strong className="coin-text">+{fmt.format(lastSync.result.coins_awarded)}</strong>{" "}
                  coins earned.
                </p>
              ) : (
                <p>No new steps since your last sync. Nothing minted.</p>
              )}
              <p className="muted small">
                {lastSync.result.buckets_changed} day(s) updated · balance{" "}
                {fmt.format(lastSync.result.coins_balance)} coins
              </p>
            </div>
          )}
        </div>
      </section>

      <section aria-labelledby="ledger-title" className="card">
        <h2 id="ledger-title">Last 14 days</h2>
        {ledger === null ? (
          <p className="muted">Loading…</p>
        ) : ledger.length === 0 ? (
          <p className="muted">No steps synced yet. Connect a tracker and hit Sync.</p>
        ) : (
          <ul className="ledger">
            {ledger.map((row) => (
              <li key={`${row.provider}-${row.bucket_start}`} className="ledger-row">
                <div>
                  <span className="ledger-day">{formatDay(row.bucket_start)}</span>
                  <span className="tag">{row.provider}</span>
                </div>
                <div className="ledger-nums">
                  <span>{fmt.format(row.raw_steps_total)} steps</span>
                  <span className="coin-text">+{fmt.format(row.coins_awarded)} coins</span>
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}

function formatDay(iso: string): string {
  // Parse YYYY-MM-DD as a local calendar date (not UTC midnight).
  const [y, m, d] = iso.split("-").map(Number);
  if (!y || !m || !d) return iso;
  return new Date(y, m - 1, d).toLocaleDateString(undefined, {
    weekday: "short",
    month: "short",
    day: "numeric",
  });
}
