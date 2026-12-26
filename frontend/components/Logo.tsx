export default function Logo({ size = 30 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden="true">
      <rect width="32" height="32" rx="8" fill="#2236d3" />
      <path d="M10 7h9l4 4v14H10z" fill="#fff" />
      <path d="M19 7v4h4" fill="#d6dbfa" />
      <rect x="6" y="16" width="20" height="3" rx="1.5" fill="#f4dd4f" />
    </svg>
  );
}
