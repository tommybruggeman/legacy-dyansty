// Link to a player page. The name rides along so the page can say "Loading Josh Allen…" on its first frame,
// before the server answers (Tommy, 2026-11-30).
export function playerPath(id: string, name?: string | null, section?: string) {
  const q = [name ? `name=${encodeURIComponent(name)}` : '', section ? `section=${section}` : ''].filter(Boolean).join('&');
  return `/player/${id}${q ? `?${q}` : ''}`;
}
