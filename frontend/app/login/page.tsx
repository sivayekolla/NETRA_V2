"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { login } from "@/lib/api";

export default function LoginPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(email, password);
      router.push("/");
    } catch {
      setError("Incorrect email or password.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="flex min-h-screen items-center justify-center p-6">
      <form
        onSubmit={submit}
        className="card w-full max-w-sm p-6"
      >
        <h1 className="text-lg font-semibold">NETRA ICCC</h1>
        <p className="mt-1 text-xs" style={{ color: "var(--text-muted)" }}>
          Integrated Command and Control Centre
        </p>

        <label className="mt-6 block text-xs" style={{ color: "var(--text-secondary)" }}>
          Email
          <input
            type="email"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            autoComplete="username"
            className="mt-1 w-full rounded border px-3 py-2 text-sm"
            style={{
              background: "var(--page-plane)",
              borderColor: "var(--border-hairline)",
              color: "var(--text-primary)",
            }}
          />
        </label>

        <label className="mt-4 block text-xs" style={{ color: "var(--text-secondary)" }}>
          Password
          <input
            type="password"
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoComplete="current-password"
            className="mt-1 w-full rounded border px-3 py-2 text-sm"
            style={{
              background: "var(--page-plane)",
              borderColor: "var(--border-hairline)",
              color: "var(--text-primary)",
            }}
          />
        </label>

        {error && (
          <p
            className="mt-3 flex items-center gap-1.5 text-xs"
            style={{ color: "var(--status-critical)" }}
          >
            <span aria-hidden>⬤</span>
            {error}
          </p>
        )}

        <button
          type="submit"
          disabled={busy}
          className="mt-6 w-full rounded px-3 py-2 text-sm font-medium disabled:opacity-50"
          style={{ background: "var(--series-1)", color: "#ffffff" }}
        >
          {busy ? "Signing in…" : "Sign in"}
        </button>
      </form>
    </main>
  );
}
