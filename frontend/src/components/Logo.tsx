// HUTZ Financials Managers logo (same geometry as branding/hutz_logo.svg).
// Bars stay brand green; arrow + lettering follow the theme (white in dark mode, charcoal in light mode).
const GREEN = "#038A49";

function Mark() {
  return (
    <>
      <rect x="259" y="534" width="24" height="96" rx="1.5" fill={GREEN} />
      <rect x="286" y="518" width="22" height="100" rx="1.5" fill={GREEN} />
      <rect x="313" y="502" width="24" height="104" rx="1.5" fill={GREEN} />
      {/* gap around the tick uses the sidebar background so it works on any theme */}
      <path d="M249 603 L281 634 L381 551" fill="none" stroke="var(--logo-gap)" strokeWidth="27" strokeLinejoin="miter" />
      <path d="M249 603 L281 634 L381 551" fill="none" stroke="var(--logo-ink)" strokeWidth="18" strokeLinejoin="miter" />
      <polygon points="394,540 365,546 387,571" fill="var(--logo-gap)" stroke="var(--logo-gap)" strokeWidth="7" strokeLinejoin="round" />
      <polygon points="394,540 365,546 387,571" fill="var(--logo-ink)" />
    </>
  );
}

export function HutzLogo({ width = 150, tagline = true }: { width?: number; tagline?: boolean }) {
  return (
    <svg viewBox={tagline ? "234 492 334 172" : "234 492 334 152"} width={width} role="img" aria-label="HUTZ Financials Managers" style={{ display: "block" }}>
      <Mark />
      <g fill="none" stroke="var(--logo-ink)" strokeWidth="10.5" strokeLinejoin="miter">
        <path d="M357.5 583 V640 M389 582 V640 M357.5 611 H389" />
        <path d="M411 582 V617 A16 16 0 0 0 443 617 V582" />
        <path d="M457 587 H500 M478.5 587 V640" />
        <path d="M508 587 H549 L513.5 635 H554" />
      </g>
      {tagline && (
        <text x="243" y="657" fontSize="13" textLength="319" lengthAdjust="spacing"
          style={{ fill: "var(--logo-ink)", fontFamily: "Montserrat, Inter, 'Segoe UI', sans-serif", fontWeight: 700 }}>
          FINANCIALS MANAGERS
        </text>
      )}
    </svg>
  );
}

/** Just the bars + tick-arrow mark (small places like the mobile header). */
export function HutzMark({ size = 28 }: { size?: number }) {
  return (
    <svg viewBox="240 496 160 146" width={size} height={size} role="img" aria-label="HUTZ" style={{ display: "block" }}>
      <Mark />
    </svg>
  );
}
