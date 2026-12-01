/** Re-mounts on every route change: the new page settles in with a short fade (none under reduced motion). */
export default function Template({ children }: { children: React.ReactNode }) {
  return <div className="route-enter">{children}</div>;
}
