import { Fragment } from 'react';

const QUOTE_RE = /(["“”][^"“”]+["“”])/g;

export function NarrativeBlock({ text }) {
  const paras = (text || '').split(/\n{2,}|\n/).filter(p => p.trim());
  return (
    <div className="narrative">
      {paras.map((para, i) => {
        const parts = para.split(QUOTE_RE);
        return (
          <p key={i} className="np">
            {parts.map((seg, j) => {
              QUOTE_RE.lastIndex = 0;
              return QUOTE_RE.test(seg)
                ? <em key={j}>{seg}</em>
                : <Fragment key={j}>{seg}</Fragment>;
            })}
          </p>
        );
      })}
    </div>
  );
}
