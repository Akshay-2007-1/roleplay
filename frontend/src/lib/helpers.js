// Deterministic accent hue per character key → stable colored avatars.
export function accentFor(key) {
  if (!key) return 'hsl(215 22% 42%)';
  if (key.toLowerCase() === 'ayanokoji') return 'hsl(208 60% 62%)';
  let h = 0;
  for (let i = 0; i < key.length; i++) h = (h * 31 + key.charCodeAt(i)) % 360;
  return `hsl(${h} 46% 58%)`;
}

export function initials(name, key) {
  const src = (name || key || '?').trim();
  const parts = src.split(/\s+/);
  if (parts.length >= 2) return (parts[0][0] + parts[1][0]).toUpperCase();
  return src.slice(0, 2).toUpperCase();
}

export function trustCls(t) { return t == null ? '' : t >= 65 ? 't-hi' : t >= 35 ? 't-mid' : 't-lo'; }

export function ringColor(t) {
  if (t == null) return 'var(--mid)';
  return t >= 65 ? 'var(--hi)' : t >= 35 ? 'var(--mid)' : 'var(--lo)';
}

export function fmtCost(c) {
  if (c == null) return '$0.00';
  if (c > 0 && c < 0.01) return '<$0.01';
  return '$' + Number(c).toFixed(c < 1 ? 4 : 2);
}

export function fmtTok(n) { return Number(n || 0).toLocaleString(); }

// Formats a project's game_datetime ("YYYY-MM-DD HH:MM") without assuming any
// project-specific epoch/"Day N" convention — the old frontend hardcoded a
// COTE-specific April 7 2024 anchor to compute "Day N", which silently broke
// for any other project. A plain date+time is universally correct.
export function formatGameTime(dt_str) {
  if (!dt_str) return { date: null, time: null };
  const [datePart, timePart] = String(dt_str).split(' ');
  if (!datePart || !timePart) return { date: dt_str, time: null };
  const [y, m, d] = datePart.split('-').map(Number);
  if (!y || !m || !d) return { date: dt_str, time: null };
  const date = new Date(y, m - 1, d);
  const label = date.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
  return { date: label, time: timePart };
}

export function keyOf(name) { return String(name).split('(')[0].trim(); }
