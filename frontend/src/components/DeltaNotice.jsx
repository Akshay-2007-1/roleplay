import { fmtCost, fmtTok, keyOf } from '../lib/helpers.js';

export function DeltaNotice({ delta, fileChanges, tokens }) {
  const pills = [];
  const d = delta || {};

  for (const [key, cd] of Object.entries(d.characters || {})) {
    // trust_delta is a per-pair dict now ({"user": 3, "karuizawa": -2}), not
    // a flat int — one event can shift trust toward multiple parties.
    const td = cd.trust_delta || {};
    for (const [target, amount] of Object.entries(td)) {
      if (!amount) continue;
      const label = target === 'user' ? key : `${key}→${target}`;
      pills.push(
        <span key={`t-${key}-${target}`} className={`dp ${amount > 0 ? 'dp-trust-up' : 'dp-trust-dn'}`}>
          ♥ {label} {amount > 0 ? '+' : ''}{amount}
        </span>
      );
    }
    if (cd.new_standalone_event) {
      pills.push(<span key={`e-${key}`} className="dp dp-event" title={cd.new_standalone_event}>{key}: {cd.new_standalone_event}</span>);
    }
  }
  for (const [key, rd] of Object.entries(d.records || {})) {
    const cd = rd.cash_delta || 0;
    if (cd !== 0) pills.push(<span key={`c-${key}`} className="dp dp-cash">¥ {key} {cd > 0 ? '+' : ''}{cd.toLocaleString()}</span>);
  }
  for (const name of (d.char_pres_add || [])) pills.push(<span key={`add-${name}`} className="dp dp-enter">→ {keyOf(name)} joined</span>);
  for (const key of (d.char_pres_remove || [])) pills.push(<span key={`rm-${key}`} className="dp dp-exit">← {key} left</span>);
  for (const name of (d.char_mentioned_add || [])) pills.push(<span key={`m-${name}`} className="dp dp-mention">◦ {keyOf(name)}</span>);
  for (const wf of (d.world_facts_add || [])) {
    const content = typeof wf === 'string' ? wf : wf.content;
    if (content) pills.push(<span key={`wf-${content}`} className="dp dp-event" title={content}>🌐 {content}</span>);
  }

  const ta = d.scene?.time_advance;
  if (ta) {
    const parts = [];
    if (ta.days) parts.push(`${ta.days}d`);
    if (ta.hours) parts.push(`${ta.hours}h`);
    if (ta.minutes) parts.push(`${ta.minutes}m`);
    if (parts.length) pills.push(<span key="time" className="dp dp-time">⏱ +{parts.join(' ')}</span>);
  }
  for (const f of (fileChanges || [])) {
    const label = f.replace('characters/', '').replace('records/bank/', '').replace('.md', '').replace('.json', '');
    if (!['SCENE', 'Char_Pres', 'Imp_dates', 'world_facts', 'cost_meter'].includes(label)) {
      pills.push(<span key={`f-${f}`} className="dp dp-file">✎ {label}</span>);
    }
  }

  const hasTok = tokens && (tokens.in || tokens.out);
  if (pills.length === 0 && !hasTok) return null;
  return (
    <div className="delta-notice">
      {pills}
      {hasTok && (
        <span className="dp dp-tokens" title="Tokens & estimated cost this turn">
          ↑{fmtTok(tokens.in)} ↓{fmtTok(tokens.out)} · {fmtCost(tokens.cost_usd)}
        </span>
      )}
    </div>
  );
}
