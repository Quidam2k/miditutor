import { useEffect, useState } from 'react';
import type { UpdateStatus } from '../../main/update';

// #9100 (Todd: "so you choose when it updates"): agents only stage a newer build beside the app.
// This button shows beside Pause while one is waiting; pressing it swaps it in and restarts
// where he was. Plain clicks only (trackball). One press: it turns to "Updating..." and stays off.
const POLL_MS = 60_000;

const when = (iso?: string) =>
  iso ? new Date(iso).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }) : '?';

export function UpdateButton() {
  const bridge = window.tutorBridge;
  const [status, setStatus] = useState<UpdateStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!bridge?.updateStatus) return;
    let live = true;
    const look = () => bridge.updateStatus?.().then((s) => { if (live) setStatus(s); }).catch(() => undefined);
    look();
    const timer = window.setInterval(look, POLL_MS);
    return () => { live = false; window.clearInterval(timer); };
  }, [bridge]);

  const last = status?.last;
  if (last && !last.ok && !status?.available) {
    return (
      <span className="text-xs text-red-300" data-testid="update-failed" title={last.error ?? ''}>
        Update didn't take; you're on the version before
      </span>
    );
  }
  if (!status?.available && !busy) return null;

  const press = async () => {
    if (busy || !bridge?.updateNow) return;
    setBusy(true);
    setError(null);
    const r = await bridge.updateNow().catch((e: unknown) => ({ ok: false as const, error: String(e) }));
    // Only a refusal comes back; on success the app restarts before it could.
    setBusy(false);
    setError(r.error);
  };

  return (
    <button
      onClick={press}
      disabled={busy}
      title={error
        ? `The update did not start: ${error}`
        : `A newer version is ready (built ${when(status?.staged?.builtAt)}). Press to restart with it; you come back to the same place.`}
      className={`rounded-md px-3 py-1 text-sm font-medium ${busy ? 'bg-gray-700 text-gray-300' : error ? 'bg-red-800 text-white' : 'bg-sky-600 text-white hover:bg-sky-500'}`}
      data-testid="update-button"
      data-staged={status?.staged?.sha ?? ''}
    >
      {busy ? 'Updating… (up to a minute)' : error ? 'Update (try again)' : '⬆ Update'}
    </button>
  );
}
