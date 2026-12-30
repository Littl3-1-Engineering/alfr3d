// The small drawn pieces of the health map: status glyphs, meters and trend lines.

import PropTypes from 'prop-types';
import { useState } from 'react';

const GLYPH = {
  ok: { label: 'Working', art: <circle cx="6" cy="6" r="3.5" fill="currentColor" /> },
  info: {
    label: 'Note',
    art: (
      <>
        <circle cx="6" cy="6" r="5" fill="none" stroke="currentColor" strokeWidth="1.5" />
        <path d="M6 5.4v3" stroke="currentColor" strokeWidth="1.5" />
        <circle cx="6" cy="3.4" r="0.9" fill="currentColor" />
      </>
    ),
  },
  warn: {
    label: 'Needs attention',
    art: <path d="M6 1 11.4 10.8H.6Z" fill="currentColor" stroke="currentColor" strokeLinejoin="round" />,
  },
  critical: {
    label: 'Not working',
    art: (
      <>
        <rect x="0.5" y="0.5" width="11" height="11" fill="currentColor" />
        <path d="m3.5 3.5 5 5m0-5-5 5" stroke="var(--theme-background)" strokeWidth="1.6" />
      </>
    ),
  },
  idle: {
    label: 'Finished',
    art: <circle cx="6" cy="6" r="3.2" fill="none" stroke="currentColor" strokeWidth="1.4" />,
  },
  unknown: {
    label: 'Unknown',
    art: <path d="M2 6h8" stroke="currentColor" strokeWidth="1.8" strokeDasharray="2 1.5" />,
  },
};

/** Shape carries the status as well as colour, so the map reads without colour vision. */
export const StatusMark = ({ status, size = 12, silent = false }) => {
  const glyph = GLYPH[status] || GLYPH.unknown;
  return (
    <svg
      viewBox="0 0 12 12"
      width={size}
      height={size}
      className={`hm-mark hm-is-${GLYPH[status] ? status : 'unknown'}`}
      role={silent ? undefined : 'img'}
      aria-label={silent ? undefined : glyph.label}
      aria-hidden={silent || undefined}
    >
      {glyph.art}
    </svg>
  );
};

StatusMark.propTypes = {
  status: PropTypes.string.isRequired,
  size: PropTypes.number,
  silent: PropTypes.bool,
};

export const Meter = ({ percent, tone = 'plain' }) => (
  <span className={`hm-meter hm-meter-${tone}`} aria-hidden="true">
    <span style={{ width: `${Math.min(100, Math.max(0, percent ?? 0))}%` }} />
  </span>
);

Meter.propTypes = { percent: PropTypes.number, tone: PropTypes.string };

const W = 240;

// Splits on missing readings: a gap in the data is drawn as a gap, not bridged.
const segments = (values, x, y) => {
  const runs = [];
  let run = [];
  values.forEach((v, i) => {
    if (v === null || v === undefined) {
      if (run.length) runs.push(run);
      run = [];
    } else {
      run.push([x(i), y(v)]);
    }
  });
  if (run.length) runs.push(run);
  return runs;
};

/** One measure over the last half hour. Pass `format` to get the hover readout. */
export const Trend = ({ values, times = [], max, height = 32, slots = 180, format = null, label = null }) => {
  const [hover, setHover] = useState(null);
  const top = max || Math.max(1, ...values.map((v) => v ?? 0));
  // Newest at the right edge, and a fixed width per sample, so a short history looks short.
  const offset = slots - values.length;
  const x = (i) => ((offset + i) / (slots - 1)) * W;
  const y = (v) => height - 2 - (Math.min(v, top) / top) * (height - 5);
  const runs = segments(values, x, y);
  const point = hover !== null && values[hover] !== null && values[hover] !== undefined ? hover : null;

  const track = (event) => {
    const box = event.currentTarget.getBoundingClientRect();
    const slot = Math.round(((event.clientX - box.left) / box.width) * (slots - 1)) - offset;
    setHover(slot >= 0 && slot < values.length ? slot : null);
  };

  return (
    <span className="hm-trend" style={{ height }}>
      <svg
        viewBox={`0 0 ${W} ${height}`}
        preserveAspectRatio="none"
        role={label ? 'img' : undefined}
        aria-label={label || undefined}
        aria-hidden={label ? undefined : 'true'}
        onPointerMove={format ? track : undefined}
        onPointerLeave={format ? () => setHover(null) : undefined}
      >
        <path d={`M0 ${height - 1.5}H${W}`} className="hm-trend-base" />
        {runs.map((run) => {
          const line = run.map(([px, py]) => `${px.toFixed(1)} ${py.toFixed(1)}`).join('L');
          const end = run[run.length - 1][0].toFixed(1);
          return (
            <g key={run[0][0]}>
              <path d={`M${run[0][0].toFixed(1)} ${height - 2}L${line}L${end} ${height - 2}Z`} className="hm-trend-fill" />
              <path d={`M${line}`} className="hm-trend-line" />
            </g>
          );
        })}
        {point !== null && <path d={`M${x(point)} 0V${height}`} className="hm-trend-cursor" />}
      </svg>
      {point !== null && (
        <span
          className="hm-trend-tip"
          style={{ left: `${(x(point) / W) * 100}%`, transform: `translateX(-${(x(point) / W) * 100}%)` }}
        >
          <b>{format(values[point])}</b>
          {times[point] && new Date(times[point] * 1000).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}
        </span>
      )}
    </span>
  );
};

Trend.propTypes = {
  values: PropTypes.arrayOf(PropTypes.number).isRequired,
  times: PropTypes.arrayOf(PropTypes.number),
  max: PropTypes.number,
  height: PropTypes.number,
  slots: PropTypes.number,
  format: PropTypes.func,
  label: PropTypes.string,
};
