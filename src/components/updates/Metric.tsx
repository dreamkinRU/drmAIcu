export default function Metric({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div className="rounded-lg border border-gray-800 bg-gray-950/60 p-3">
      <div className="text-[10px] uppercase tracking-wide text-gray-500">{label}</div>
      <div className="font-mono text-sm text-gray-200 mt-1 break-all">{value}</div>
      {sub && <div className="text-[10px] font-mono text-gray-500 mt-1 break-all">{sub}</div>}
    </div>
  );
}
