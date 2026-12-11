interface BrandMarkProps {
  size?: number;
  thinking?: boolean;
  interactive?: boolean;
  className?: string;
}

const ANGLES = [0, 60, 120, 180, 240, 300];

export function BrandMark({
  size = 24,
  thinking = false,
  interactive = true,
  className = "",
}: BrandMarkProps) {
  const modeClass = thinking
    ? "brand-mark--thinking"
    : interactive
      ? "brand-mark--interactive"
      : "";

  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      aria-hidden="true"
      className={`brand-mark shrink-0 ${modeClass} ${className}`.trim()}
    >
      <g className="brand-mark-ring">
        {ANGLES.map((angle, idx) => {
          const isEven = idx % 2 === 0;
          return (
            <path
              key={angle}
              d="M12 8.6L14.4 2.7L19 5.9L14.9 10.1Z"
              fill="currentColor"
              fillOpacity={isEven ? 1 : 0.38}
              className={isEven ? "brand-mark-blade-even" : "brand-mark-blade-odd"}
              transform={`rotate(${angle} 12 12)`}
            />
          );
        })}
      </g>
    </svg>
  );
}
