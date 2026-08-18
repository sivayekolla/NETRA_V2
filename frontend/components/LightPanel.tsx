"use client";

import { useState } from "react";
import { api } from "@/lib/api";
import type { Fixture } from "@/lib/types";

interface Props {
  fixtures: Fixture[];
  onChanged: () => void;
}

const MODE_LABEL: Record<Fixture["mode"], string> = {
  auto: "Auto",
  on: "Manual on",
  off: "Manual off",
  schedule: "Scheduled",
  emergency: "EMERGENCY",
};

export function LightPanel({ fixtures, onChanged }: Props) {
  const [busy, setBusy] = useState<string | null>(null);

  const command = async (fixture: Fixture, level: number, mode: string) => {
    setBusy(fixture.id);
    try {
      await api.commandFixture(fixture.id, level, mode, "console");
      onChanged();
    } catch (error) {
      console.error(error);
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="card">
      <div
        className="flex items-center justify-between border-b px-4 py-3"
        style={{ borderColor: "var(--border-hairline)" }}
      >
        <h2 className="text-sm font-semibold">Lighting (LMS)</h2>
        <span className="text-xs" style={{ color: "var(--text-muted)" }}>
          {fixtures.filter((f) => f.level > 0).length}/{fixtures.length} lit
        </span>
      </div>

      <div className="divide-y" style={{ borderColor: "var(--border-hairline)" }}>
        {fixtures.map((fixture) => {
          const emergency = fixture.mode === "emergency";
          return (
            <div key={fixture.id} className="px-4 py-3">
              <div className="flex items-center justify-between gap-2">
                <div className="min-w-0">
                  <div
                    className="truncate text-sm"
                    style={{ color: "var(--text-primary)" }}
                  >
                    {fixture.name}
                  </div>
                  <div className="text-xs" style={{ color: "var(--text-muted)" }}>
                    ch {fixture.relay_channel} ·{" "}
                    {fixture.dimmable ? "dimmable" : "relay"} ·{" "}
                    {fixture.rated_watts ?? "—"} W
                  </div>
                </div>

                <div className="flex items-center gap-1.5 whitespace-nowrap">
                  <span
                    aria-hidden
                    className={emergency ? "pulse-critical" : undefined}
                    style={{
                      color: emergency
                        ? "var(--status-critical)"
                        : fixture.level > 0
                          ? "var(--status-good)"
                          : "var(--text-muted)",
                    }}
                  >
                    {emergency ? "⬤" : fixture.level > 0 ? "●" : "○"}
                  </span>
                  <span
                    className="text-xs tabular"
                    style={{
                      color: emergency
                        ? "var(--status-critical)"
                        : "var(--text-secondary)",
                    }}
                  >
                    {MODE_LABEL[fixture.mode]} · {fixture.level}%
                  </span>
                </div>
              </div>

              <div className="mt-2 flex items-center gap-2">
                <button
                  disabled={busy === fixture.id}
                  onClick={() => command(fixture, 0, "off")}
                  className="rounded border px-2 py-0.5 text-xs disabled:opacity-40"
                  style={{
                    borderColor: "var(--border-hairline)",
                    color: "var(--text-secondary)",
                  }}
                >
                  Off
                </button>
                <button
                  disabled={busy === fixture.id}
                  onClick={() => command(fixture, 100, "on")}
                  className="rounded border px-2 py-0.5 text-xs disabled:opacity-40"
                  style={{
                    borderColor: "var(--border-hairline)",
                    color: "var(--text-secondary)",
                  }}
                >
                  On
                </button>
                <button
                  disabled={busy === fixture.id}
                  onClick={() => command(fixture, fixture.level, "auto")}
                  className="rounded border px-2 py-0.5 text-xs disabled:opacity-40"
                  style={{
                    borderColor: "var(--border-hairline)",
                    color: "var(--text-secondary)",
                  }}
                >
                  Auto
                </button>

                {fixture.dimmable && (
                  <input
                    type="range"
                    min={0}
                    max={100}
                    step={5}
                    defaultValue={fixture.level}
                    disabled={busy === fixture.id}
                    onMouseUp={(e) =>
                      command(fixture, Number(e.currentTarget.value), "on")
                    }
                    className="ml-auto w-24"
                    aria-label={`${fixture.name} brightness`}
                  />
                )}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
