import { useState } from "react";
import type { FormEvent } from "react";
import { useAuth } from "../auth";

export default function SignIn() {
  const { login } = useAuth();
  const [email, setEmail] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function onSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(email.trim());
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sign-in failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card signin" aria-labelledby="signin-title">
      <img src="/icon.svg" alt="" width={72} height={72} className="signin-logo" />
      <h1 id="signin-title">StepBound</h1>
      <p className="muted">Every step is a roll of the dice.</p>

      <form onSubmit={onSubmit} className="stack">
        <div className="field">
          <label htmlFor="email">Email</label>
          <input
            id="email"
            name="email"
            type="email"
            autoComplete="email"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder="hero@example.com"
          />
        </div>
        {error && (
          <p className="alert alert-error" role="alert">
            {error}
          </p>
        )}
        <button type="submit" className="btn btn-primary" disabled={busy || !email.trim()}>
          {busy ? "Entering…" : "Enter the realm"}
        </button>
      </form>
      <p className="muted small">
        Development sign-in: no password, available only while the mock provider is enabled on the
        server.
      </p>
    </section>
  );
}
