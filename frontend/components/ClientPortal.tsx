"use client";

import { useMemo, useState } from "react";
import { api } from "@/lib/api";
import type { Client } from "@/lib/types";

export function ClientPortal({ clients, onRegistered }: { clients: Client[]; onRegistered: () => void }) {
  const [form, setForm] = useState({ organization: "", contact_name: "", email: "", phone: "" });
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const rows = useMemo(() => clients.filter((client) => `${client.organization} ${client.contact_name} ${client.email}`.toLowerCase().includes(query.toLowerCase())), [clients, query]);
  const register = async (event: React.FormEvent) => {
    event.preventDefault(); setBusy(true); setMessage(null);
    try { const registered = await api.registerClient(form); setForm({ organization: "", contact_name: "", email: "", phone: "" }); setMessage(`Client registered. Initial password: ${registered.initial_password}`); onRegistered(); }
    catch (error) { setMessage(error instanceof Error ? error.message : "Registration failed."); }
    finally { setBusy(false); }
  };
  return <section id="clients" className="card p-4">
    <div className="flex flex-wrap items-end justify-between gap-3"><div><h2 className="text-sm font-semibold">Client portal</h2><p className="mt-0.5 text-xs" style={{ color: "var(--text-muted)" }}>Register client organizations and contacts</p></div><span className="chip">{clients.length} registered</span></div>
    <div className="mt-4 grid gap-5 lg:grid-cols-[minmax(0,320px)_1fr]">
      <form onSubmit={register} className="grid gap-3 border-r-0 pr-0 lg:border-r lg:pr-5" style={{ borderColor: "var(--border-hairline)" }}>
        {[['organization','Organization'],['contact_name','Contact name'],['email','Email'],['phone','Phone (optional)']].map(([key,label]) => <label key={key} className="text-xs" style={{ color: "var(--text-secondary)" }}>{label}<input required={key !== 'phone'} type={key === 'email' ? 'email' : 'text'} value={form[key as keyof typeof form]} onChange={(event) => setForm({ ...form, [key]: event.target.value })} className="mt-1 w-full rounded border px-3 py-2 text-sm" style={{ background: "var(--page-plane)", borderColor: "var(--border-hairline)", color: "var(--text-primary)" }} /></label>)}
        <button disabled={busy} className="rounded px-3 py-2 text-sm font-medium disabled:opacity-50" style={{ background: "var(--accent)", color: "#fff" }}>{busy ? "Registering..." : "Register client"}</button>
        {message && <p className="text-xs" style={{ color: message.startsWith("Client registered.") ? "var(--status-good)" : "var(--status-critical)" }}>{message}</p>}
      </form>
      <div><input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search clients" className="w-full rounded border px-3 py-2 text-sm" style={{ background: "var(--surface-2)", borderColor: "var(--border-hairline)", color: "var(--text-primary)" }} />
        <div className="mt-3 max-h-64 overflow-auto"><table className="w-full text-left text-xs"><thead style={{ color: "var(--text-muted)" }}><tr><th className="pb-2 font-medium">Organization</th><th className="pb-2 font-medium">Contact</th><th className="pb-2 font-medium">Registered</th></tr></thead><tbody>{rows.map((client) => <tr key={client.id} className="border-t" style={{ borderColor: "var(--border-hairline)" }}><td className="py-2"><div>{client.organization}</div><div style={{ color: "var(--text-muted)" }}>{client.email}</div></td><td className="py-2">{client.contact_name}{client.phone && <div style={{ color: "var(--text-muted)" }}>{client.phone}</div>}</td><td className="py-2" style={{ color: "var(--text-muted)" }}>{new Date(client.created_at).toLocaleDateString()}</td></tr>)}</tbody></table>{rows.length === 0 && <p className="py-8 text-center text-sm" style={{ color: "var(--text-muted)" }}>No clients registered.</p>}</div>
      </div>
    </div>
  </section>;
}