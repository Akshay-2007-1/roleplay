import { formatGameTime } from '../lib/helpers.js';

export function SceneCard({ scene }) {
  const { date, time } = formatGameTime(scene?.game_datetime);
  const flags = Array.isArray(scene?.active_flags) ? scene.active_flags.filter(Boolean) : [];
  return (
    <div className="scene-card">
      <div className="scene-daytime">
        <span className="scene-day">{date || '—'}</span>
        <span className="scene-clock">{time || '··:··'}</span>
      </div>
      <div className="scene-loc">
        <span className="scene-loc-pin" aria-hidden="true">◆</span>
        <span>{scene?.location || 'Location unknown'}</span>
      </div>
      {flags.length > 0 && (
        <div className="scene-flags">
          {flags.map((f, i) => <span className="scene-flag" key={i}>{f}</span>)}
        </div>
      )}
    </div>
  );
}
