import { accentFor, initials, trustCls, ringColor } from '../lib/helpers.js';

export function Roster({ stats }) {
  const entries = Object.entries(stats || {});
  // Player (ayanokoji) first, then by trust desc. Trust is now a per-pair
  // dict ({"user": 63, "karuizawa": 40, ...}) — the sidebar shows trust
  // toward the player specifically ("user"), since that's what's meaningful
  // to display in a single-column roster view.
  const trustToward = (s) => {
    if (s.trust == null) return null;
    if (typeof s.trust === 'object') return s.trust.user ?? null;
    return s.trust; // legacy scalar, back-compat
  };
  entries.sort(([ka, a], [kb, b]) => {
    if (ka === 'ayanokoji') return -1;
    if (kb === 'ayanokoji') return 1;
    return (trustToward(b) ?? -1) - (trustToward(a) ?? -1);
  });
  if (entries.length === 0) {
    return <div className="roster-empty">No characters in the scene yet.</div>;
  }
  return (
    <>
      {entries.map(([key, s]) => {
        const isPlayer = key === 'ayanokoji';
        const t = trustToward(s);
        return (
          <div className={`rost-item ${isPlayer ? 'is-player' : ''}`} key={key}>
            <div className="avatar-ring" style={{
              '--t': t ?? 50, '--ring-color': isPlayer ? 'var(--player)' : ringColor(t),
            }}>
              <div className="avatar" style={{ '--accent': accentFor(key) }}>
                {initials(s.name, key)}
              </div>
            </div>
            <div className="rost-body">
              <div className="rost-name">{s.name || key}</div>
              <div className="rost-meta">
                {t != null && <span className={`rost-trust ${trustCls(t)}`}>♥ {t}</span>}
                {isPlayer && t == null && <span className="rost-trust" style={{color:'var(--player)'}}>you</span>}
                {s.cash != null && <span className="rost-cash">¥{Number(s.cash).toLocaleString()}</span>}
              </div>
            </div>
          </div>
        );
      })}
    </>
  );
}
