import { NavLink, Navigate, Route, Routes } from "react-router";
import { useAuth } from "./auth";
import SignIn from "./pages/SignIn";
import Home from "./pages/Home";
import Connect from "./pages/Connect";

export default function App() {
  const { user, loading, error, logout } = useAuth();

  if (loading) {
    return (
      <main className="shell center" aria-busy="true">
        <p className="muted">Loading your adventure…</p>
      </main>
    );
  }

  if (!user) {
    return (
      <main className="shell">
        {error && (
          <p className="alert alert-error" role="alert">
            {error}
          </p>
        )}
        <SignIn />
      </main>
    );
  }

  return (
    <div className="app">
      <a className="skip-link" href="#main">
        Skip to content
      </a>
      <header className="topbar">
        <span className="brand">
          <img src="/icon.svg" alt="" width={28} height={28} />
          StepBound
        </span>
        <nav aria-label="Main">
          <NavLink to="/" end className="navlink">
            Home
          </NavLink>
          <NavLink to="/connect" className="navlink">
            Connect
          </NavLink>
        </nav>
        <button type="button" className="btn btn-ghost btn-sm" onClick={() => void logout()}>
          Sign out
        </button>
      </header>
      <main id="main" className="shell" tabIndex={-1}>
        <p className="muted small signed-in">Signed in as {user.email}</p>
        <Routes>
          <Route path="/" element={<Home />} />
          <Route path="/connect" element={<Connect />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </main>
    </div>
  );
}
