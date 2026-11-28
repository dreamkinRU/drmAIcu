export default function ProgressBar({ label, active }: { label: string; active: boolean }) {
  return (
    <div
      role="progressbar"
      aria-busy={active}
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      className="h-2 overflow-hidden rounded bg-gray-800"
    >
      {active && (
        <div className="h-full w-1/3 animate-pulse rounded bg-cyan-500 motion-reduce:animate-none motion-reduce:w-full" />
      )}
    </div>
  );
}
