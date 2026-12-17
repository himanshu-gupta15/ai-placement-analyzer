/** A score ring with the number in the middle. The band word is shown beside it by the caller. */
export function ScoreRing({ score, color, size = 180 }: { score: number; color: string; size?: number }) {
  const stroke = Math.round(size / 15);
  const r = (size - stroke) / 2 - 2;
  const length = 2 * Math.PI * r;
  const filled = (Math.min(100, Math.max(0, score)) / 100) * length;
  return (
    <div className="relative shrink-0" style={{ width: size, height: size }}>
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} aria-hidden>
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="var(--muted)" strokeWidth={stroke} />
        {filled > 0 ? (
          <circle
            cx={size / 2}
            cy={size / 2}
            r={r}
            fill="none"
            stroke={color}
            strokeWidth={stroke}
            strokeLinecap="round"
            strokeDasharray={`${filled} ${length}`}
            transform={`rotate(-90 ${size / 2} ${size / 2})`}
          />
        ) : null}
      </svg>
      <p className="absolute inset-0 flex flex-col items-center justify-center leading-none font-semibold tabular-nums">
        <span className="tracking-[-0.04em]" style={{ fontSize: size * 0.29 }}>{Math.round(score)}</span>
        {size >= 140 ? <span className="label-caps mt-1.5 font-normal">of 100</span> : <span className="sr-only"> of 100</span>}
      </p>
    </div>
  );
}
