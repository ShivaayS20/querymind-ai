import { type FormEvent, useEffect, useState } from "react";
import { api, setToken } from "../api/client";
import { ErrorBox } from "../components/Status";
import { errorText } from "../components/useAsync";

export function Login({ onLogin }: { onLogin: () => void }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [demo, setDemo] = useState(false);

  useEffect(() => {
    // Without an answer the page is a plain sign-in form.
    api.authOptions().then((o) => setDemo(o.demo)).catch(() => {});
  }, []);

  async function enter(getAccess: () => Promise<{ access_token: string }>) {
    setBusy(true);
    setError(null);
    try {
      setToken((await getAccess()).access_token);
      onLogin();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    void enter(() => api.login(email, password));
  }

  return (
    <main className="login">
      <div className="card">
        <div>
          <h1>QueryMind AI</h1>
          <p className="muted">
            Upload a sales file and see what changed, why it changed, and the SQL behind every number.
          </p>
        </div>
        <ErrorBox message={error} />
        {demo && (
          <div className="demo">
            <button type="button" disabled={busy} onClick={() => void enter(api.demo)}>
              {busy ? "Opening…" : "Try the demo"}
            </button>
            <p className="muted small">No account needed. Sample shop data, view-only.</p>
          </div>
        )}
        <form onSubmit={submit}>
          {demo && <h2>Sign in</h2>}
          <label>
            Email
            <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} required
                   autoComplete="username" />
          </label>
          <label>
            Password
            <input type="password" value={password} onChange={(e) => setPassword(e.target.value)}
                   required autoComplete="current-password" />
          </label>
          <button type="submit" className={demo ? "secondary" : ""} disabled={busy}>Sign in</button>
        </form>
      </div>
    </main>
  );
}
