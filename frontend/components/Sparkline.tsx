"use client";

interface Props {
  /** Newest last. Fewer than 2 points renders nothing. */
  points: number[];
  /** Stroke colour. Never the violet accent — see globals.css. */
  color?: string;
  width?: number;
  height?: number;
  /** Reference level drawn as a dashed rule, e.g. a warning threshold. */
  threshold?: number | null;
  className?: string;
}

/**
 * A 12-ish point trend line for a stat tile.
 *
 * Deliberately spare: 2px stroke, one soft fill, a single end dot, no axes,
 * no gridlines and no point labels. A sparkline's job is the shape of the
 * trend, and the tile's value already carries the number — a value beside
 * every point would be chaos and goes unread.
 *
 * The dashed rule is reserved for a real threshold. Dashing a gridline reads
 * as "projection" or "threshold" when it is neither, so there are no dashed
 * gridlines anywhere in this dashboard.
 */
export function Sparkline({
  points,
  color = "var(--text-muted)",
  width = 140,
  height = 36,
  threshold = null,
  className,
}: Props) {
  if (points.length < 2) {
    return <div style={{ width, height }} aria-hidden />;
  }

  const pad = 3;
  const lo = Math.min(...points, threshold ?? Infinity);
  const hi = Math.max(...points, threshold ?? -Infinity);
  // A flat series would divide by zero; give it a band so it draws mid-height.
  const span = hi - lo || Math.max(Math.abs(hi), 1);

  const x = (i: number) => pad + (i * (width - pad * 2)) / (points.length - 1);
  const y = (v: number) =>
    height - pad - ((v - lo) / span) * (height - pad * 2);

  const line = points.map((v, i) => `${x(i)},${y(v)}`).join(" ");
  const area = `${pad},${height} ${line} ${width - pad},${height}`;
  const id = `spark-${Math.abs(
    points.reduce((a, v, i) => a + v * (i + 1), points.length),
  )
    .toFixed(3)
    .replace(".", "")}`;

  return (
    <svg
      width={width}
      height={height}
      viewBox={`0 0 ${width} ${height}`}
      className={className}
      role="img"
      aria-label={`Trend, ${points.length} samples, latest ${points[points.length - 1]}`}
    >
      <defs>
        <linearGradient id={id} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={color} stopOpacity="0.22" />
          <stop offset="100%" stopColor={color} stopOpacity="0" />
        </linearGradient>
      </defs>

      <polygon points={area} fill={`url(#${id})`} />

      {threshold != null && threshold >= lo && threshold <= hi && (
        <line
          x1={pad}
          x2={width - pad}
          y1={y(threshold)}
          y2={y(threshold)}
          stroke="var(--baseline)"
          strokeWidth="1"
          strokeDasharray="3 3"
        />
      )}

      <polyline
        points={line}
        fill="none"
        stroke={color}
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />

      {/* Direct-label the endpoint only — the one point that means "now". The
          2px surface ring keeps it legible where it lands on the fill. */}
      <circle
        cx={x(points.length - 1)}
        cy={y(points[points.length - 1])}
        r="3"
        fill={color}
        stroke="var(--surface-1)"
        strokeWidth="2"
      />
    </svg>
  );
}
