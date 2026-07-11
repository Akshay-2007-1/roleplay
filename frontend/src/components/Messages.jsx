import { accentFor, initials } from '../lib/helpers.js';

export function CharMsg({ speaker, charKey }) {
  return (
    <div className="char-head">
      <div className="char-avatar" style={{ '--accent': accentFor(charKey) }}>{initials(speaker, charKey)}</div>
      <span className="char-name">{speaker}</span>
      <span className="char-accent-line" aria-hidden="true" />
    </div>
  );
}

export function PlayerMsg({ text }) {
  return (
    <div className="msg-player">
      <div className="player-head">
        <span className="player-label">You</span>
        <span className="player-dot" aria-hidden="true" />
      </div>
      <div className="player-bubble">{text}</div>
    </div>
  );
}

export function TypingIndicator() {
  return (
    <div className="msg-typing" aria-live="polite" aria-label="Narrator is writing">
      <div className="typing-dots"><span/><span/><span/></div>
    </div>
  );
}
