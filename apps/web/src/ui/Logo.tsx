/** A path that ends in a check point: the shape every workflow takes in the interface. */
export function Logo({ size = 26 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 26 26" aria-hidden="true">
      <path d="M5 5v9a6 6 0 0 0 6 6h4" fill="none" stroke="currentColor" strokeWidth="2.5" />
      <circle cx="5" cy="5" r="3" fill="currentColor" />
      <rect x="15.5" y="15.5" width="8" height="8" rx="1.2" fill="currentColor" transform="rotate(45 19.5 19.5)" />
    </svg>
  )
}
