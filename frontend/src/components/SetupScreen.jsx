import { useEffect, useState } from 'react';
import { api } from '../api.js';
import { accentFor, initials } from '../lib/helpers.js';

export function SetupScreen({ project, onStarted, onCancel, canCancel }) {
  const [roster, setRoster] = useState(null);
  const [selected, setSelected] = useState(new Set());
  const [location, setLocation] = useState('');
  const [timeLabel, setTimeLabel] = useState('');
  const [sceneText, setSceneText] = useState('');
  const [rosterLocked, setRosterLocked] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    setRoster(null);
    setSelected(new Set());
    setError('');
    api.projectRoster(project).then(setRoster).catch(e => setError(e.message));
  }, [project]);

  const toggle = (key) => {
    setSelected(prev => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key); else next.add(key);
      return next;
    });
  };

  const submit = async () => {
    if (selected.size === 0) { setError('Choose at least one character.'); return; }
    if (!location.trim()) { setError('Location is required.'); return; }
    if (!sceneText.trim()) { setError('Scene text is required.'); return; }
    setSubmitting(true);
    setError('');
    try {
      await api.startSession({
        present_characters: Array.from(selected),
        scene_text: sceneText.trim(),
        location: location.trim(),
        time_label: timeLabel.trim() || null,
        roster_locked: rosterLocked,
      });
      onStarted();
    } catch (e) {
      setError(e.message);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="setup-screen">
      <div className="setup-card">
        <div className="setup-title">Start a new session</div>
        <div className="setup-sub">
          Pick who's present, set the opening scene. {rosterLocked
            ? 'Roster locked — no one else can enter or leave once this starts.'
            : 'Roster unlocked — characters may enter/exit as the story develops.'}
        </div>

        <div className="setup-label">Present characters</div>
        {!roster && !error && <div className="roster-empty">Loading roster…</div>}
        {roster && (
          <div className="char-grid">
            {Object.entries(roster).map(([key, c]) => (
              <button
                key={key}
                type="button"
                className={`char-chip ${selected.has(key) ? 'selected' : ''}`}
                onClick={() => toggle(key)}
              >
                <div className="char-chip-avatar" style={{ '--accent': accentFor(key) }}>
                  {initials(c.name, key)}
                </div>
                <span className="char-chip-name">{c.name || key}</span>
              </button>
            ))}
          </div>
        )}

        <div className="setup-label">Opening scene</div>
        <div className="setup-row">
          <div className="setup-field">
            <input
              className="setup-input" placeholder="Location (e.g. Thousand Sunny deck)"
              value={location} onChange={e => setLocation(e.target.value)}
            />
          </div>
          <div className="setup-field">
            <input
              className="setup-input" placeholder="Time (optional, e.g. Late afternoon)"
              value={timeLabel} onChange={e => setTimeLabel(e.target.value)}
            />
          </div>
        </div>
        <div className="setup-field" style={{ marginTop: 8 }}>
          <textarea
            className="setup-textarea" placeholder="Describe how the scene opens…"
            value={sceneText} onChange={e => setSceneText(e.target.value)}
          />
        </div>

        <label className="setup-lock">
          <input type="checkbox" checked={rosterLocked} onChange={e => setRosterLocked(e.target.checked)} />
          Lock roster (no arrivals/departures for this session)
        </label>

        {error && <div className="setup-error">{error}</div>}

        <button className="btn-start" onClick={submit} disabled={submitting}>
          {submitting ? 'Starting…' : 'Start Session'}
        </button>
        {canCancel && (
          <button className="btn-cancel" style={{ width: '100%', marginTop: 8 }} onClick={onCancel}>
            Cancel
          </button>
        )}
      </div>
    </div>
  );
}
