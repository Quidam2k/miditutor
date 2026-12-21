// #8334: run heavy work only after the browser has painted what the tap changed (a pressed tab,
// a spinner). requestAnimationFrame runs just before the next paint, so a timeout queued from it
// runs just after. Returns a cancel function.
export function afterPaint(fn: () => void): () => void {
  let timer: number | undefined;
  const frame = requestAnimationFrame(() => {
    timer = window.setTimeout(fn, 0);
  });
  return () => {
    cancelAnimationFrame(frame);
    window.clearTimeout(timer);
  };
}
