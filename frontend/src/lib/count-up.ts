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
