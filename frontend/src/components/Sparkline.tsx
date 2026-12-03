interface SparklineProps {
  points: number[];
  delta?: number | null;
}

export function Sparkline({ points, delta }: SparklineProps) {
  if (!points || points.length < 2) {
    return <span className="delta-muted mono">—</span>;
  }

  const width = 60;
  const height = 22;
  const pad = 2;
  const min = Math.min(...points);
  const max = Math.max(...points);
  const range = Math.max(max - min, 0.01);

  const coords = points
    .map((p, idx) => {
      const x = pad + (idx / (points.length - 1)) * (width - pad * 2);
      const y = height - pad - ((p - min) / range) * (height - pad * 2);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(' ');

  const stroke =
    delta !== null && delta !== undefined
      ? delta > 0.005
        ? 'var(--positive)'
        : delta < -0.005
        ? 'var(--negative)'
        : 'var(--text-muted)'
      : 'var(--accent)';

  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} aria-hidden="true">
      <polyline
        fill="none"
        stroke={stroke}
        strokeWidth="1.5"
        strokeLinejoin="round"
        strokeLinecap="round"
        points={coords}
      />
    </svg>
  );
}
