import { useCallback, useEffect, useState } from "react";
import { useSearchParams } from "react-router";
import { api } from "../api";
import type { DataContract, OAuthConnection, ProviderName } from "../api";
import PrivacyBadge from "../components/PrivacyBadge";

const SHOW_MOCK_TOOLS: boolean =
  import.meta.env.DEV || import.meta.env.VITE_ENABLE_MOCK === "true";

const PROVIDERS: { name: ProviderName; label: string; blurb: string; devOnly: boolean }[] = [
  { name: "fitbit", label: "Fitbit", blurb: "Daily step totals via Google Health (sign in with the Google account linked to your Fitbit).", devOnly: false },
  { name: "mock", label: "Mock tracker", blurb: "Development provider. No external account.", devOnly: true },
];

function errText(e: unknown): string {
  return e instanceof Error ? e.message : "Something went wrong.";
}

export default function Connect() {
  const [params, setParams] = useSearchParams();
  const [connections, setConnections] = useState<OAuthConnection[] | null>(null);
  const [contract, setContract] = useState<DataContract | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setConnections(await api.connections());
    } catch (e) {
      setError(errText(e));
    }
  }, []);

  useEffect(() => {
    void load();
    api
      .dataContract()
      .then(setContract)
      .catch(() => setContract(null)); // badge is static; the contract details are a bonus
  }, [load]);

  // Handle the OAuth callback's redirect back here: /connect?status=ok[&provider=fitbit]
  useEffect(() => {
    const status = params.get("status");
    if (!status) return;
    const provider = params.get("provider");
    const who = provider ? ` ${labelFor(provider)}` : "";
    if (status === "ok") {
      setNotice(`Connected${who}. Only step counts will be read.`);
      void load();
    } else {
      const reason = params.get("reason") ?? params.get("error");
      setError(`Connection${who} failed${reason ? `: ${reason}` : "."}`);
    }
    // Strip the params so a refresh doesn't replay the message.
    setParams({}, { replace: true });
  }, [params, setParams, load]);

  async function onDisconnect(provider: string) {
    setBusy(provider);
    setError(null);
    setNotice(null);
    try {
      await api.disconnect(provider);
      setNotice(`${labelFor(provider)} disconnected and its token revoked.`);
      await load();
    } catch (e) {
      setError(errText(e));
    } finally {
      setBusy(null);
    }
  }

  function onConnect(provider: ProviderName) {
    setBusy(provider);
    api.startOAuth(provider); // full-page navigation
  }

  const connectedBy = new Map<string, OAuthConnection>(
    (connections ?? []).filter((c) => c.connected !== false).map((c) => [c.provider, c] as const),
  );
  const visible = PROVIDERS.filter((p) => !p.devOnly || SHOW_MOCK_TOOLS);

  return (
    <div className="stack-lg">
      <h1 className="page-title">Connect a tracker</h1>

      <PrivacyBadge />

      <div aria-live="polite">
        {notice && <p className="alert alert-ok">{notice}</p>}
        {error && (
          <p className="alert alert-error" role="alert">
            {error}
          </p>
        )}
      </div>

      <ul className="providers">
        {visible.map((p) => {
          const conn = connectedBy.get(p.name);
          return (
            <li key={p.name} className="card provider">
              <div className="provider-head">
                <h2>{p.label}</h2>
                <span className={`status-pill ${conn ? "is-on" : "is-off"}`}>
                  {conn ? "Connected" : "Not connected"}
                </span>
              </div>
              <p className="muted small">{p.blurb}</p>
              {conn && (
                <p className="muted small">
                  Last synced: {conn.last_synced_at ? new Date(conn.last_synced_at).toLocaleString() : "never"}
                  {scopesText(conn) && <> · Scopes: {scopesText(conn)}</>}
                </p>
              )}
              {connections === null ? null : conn ? (
                <button
                  type="button"
                  className="btn btn-danger btn-block"
                  onClick={() => void onDisconnect(p.name)}
                  disabled={busy !== null}
                >
                  {busy === p.name ? "Revoking…" : "Disconnect & Revoke Token"}
                </button>
              ) : (
                <button
                  type="button"
                  className="btn btn-primary btn-block"
                  onClick={() => onConnect(p.name)}
                  disabled={busy !== null}
                >
                  {busy === p.name ? "Redirecting…" : `Connect ${p.label}`}
                </button>
              )}
            </li>
          );
        })}
      </ul>

      {contract && (
        <details className="card contract">
          <summary>Data contract from the server</summary>
          <div className="contract-cols">
            <div>
              <h3 className="small-heading">Collected</h3>
              <ul>
                {contract.collected.map((c) => (
                  <li key={c.data}>
                    <strong>{c.data}</strong>: {c.detail}
                  </li>
                ))}
              </ul>
            </div>
            <div>
              <h3 className="small-heading">Never requested</h3>
              <ul>
                {contract.never_requested.map((c) => (
                  <li key={c.data}>
                    <strong>{c.data}</strong>: {c.detail}
                  </li>
                ))}
              </ul>
            </div>
          </div>
          {contract.providers
            .filter((p) => p.note)
            .map((p) => (
              <p key={p.provider} className="muted">
                <strong>{labelFor(p.provider)}:</strong> {p.note}
              </p>
            ))}
          <p className="muted">{contract.retention}</p>
        </details>
      )}
    </div>
  );
}

function labelFor(provider: string): string {
  return PROVIDERS.find((p) => p.name === provider)?.label ?? provider;
}

/** Tolerate scopes arriving as a list or as the DB's space-separated string. */
function scopesText(conn: OAuthConnection): string {
  const raw: unknown = conn.scopes;
  if (Array.isArray(raw)) return raw.join(", ");
  if (typeof raw === "string") return raw.split(/\s+/).filter(Boolean).join(", ");
  return "";
}
