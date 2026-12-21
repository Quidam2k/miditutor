/** #8334: a small spinner for "working on it". */
export function Spinner({ className = 'h-3.5 w-3.5' }: { className?: string }) {
  return (
    <span
      aria-hidden
      className={`inline-block animate-spin rounded-full border-2 border-current border-t-transparent ${className}`}
    />
  );
}
