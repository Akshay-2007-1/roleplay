import { fmtCost, fmtTok } from '../lib/helpers.js';

export function CostMeter({ session }) {
  const s = session || {};
  return (
    <div className="meter" title="Estimated cost — your provider invoice is authoritative">
      <div className="meter-left">
        <span className="meter-label">{s.project ? `${s.project} · est. cost` : 'Session · est. cost'}</span>
        <span className="meter-cost">{fmtCost(s.cost_usd)}</span>
      </div>
      <div className="meter-right">
        <div>↑{fmtTok(s.in)} ↓{fmtTok(s.out)}</div>
        <div className="meter-est">{s.turns || 0} turns</div>
      </div>
    </div>
  );
}
