// The arithmetic of the count-up tween, apart from React and the DOM so node --test can run it.
// No non-erasable TypeScript, relative imports with extensions.

/** Half a second, ease-out: the number settles quickly and never feels like it is stalling. */
export const COUNT_UP_SECONDS = 0.52;
export const COUNT_UP_EASE: [number, number, number, number] = [0.22, 1, 0.36, 1];

/** Whether a change from `from` to `to` should animate at all. */
export function shouldTween(opts: { enabled: boolean; from: number; to: number; reducedMotion: boolean }): boolean {
  const { enabled, from, to, reducedMotion } = opts;
  return enabled && !reducedMotion && from !== to && Number.isFinite(from) && Number.isFinite(to);
}

/** Cubic ease-out, 0 to 1. */
export function easeOutCubic(t: number): number {
  const c = Math.min(1, Math.max(0, t));
  return 1 - Math.pow(1 - c, 3);
}

/** The number to show at progress t (0 to 1) of a count from `from` to `to`. Ends exactly on `to`. */
export function tweenValue(from: number, to: number, t: number): number {
  if (t >= 1) return to;
  return from + (to - from) * easeOutCubic(t);
}
