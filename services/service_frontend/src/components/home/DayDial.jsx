import PropTypes from 'prop-types';

// The Core, as a clock face for the day: midnight at the top, one turn is 24 hours. The outer ring
// is how much of today has gone and what is still to come; the inner ring counts down the last hour
// before something, half a circle being half an hour. Colours are the theme's (home.css).

const TICKS = Array.from({ length: 96 }, (_, i) => i); // one per quarter of an hour

const point = (radius, degrees) => {
  const angle = ((degrees - 90) * Math.PI) / 180;
  return [200 + radius * Math.cos(angle), 200 + radius * Math.sin(angle)].map((n) => n.toFixed(1));
};

const arc = (radius, from, to) => {
  const end = Math.min(to, from + 359.9);
  const [x1, y1] = point(radius, from);
  const [x2, y2] = point(radius, end);
  return `M${x1} ${y1}A${radius} ${radius} 0 ${end - from > 180 ? 1 : 0} 1 ${x2} ${y2}`;
};

const DayDial = ({ hour, eventHours = [], left = null, label }) => {
  const [nowX, nowY] = point(170, hour * 15);
  return (
    <svg className="day-dial" viewBox="0 0 400 400" role="img" aria-label={label}>
      {TICKS.map((i) => {
        const [x1, y1] = point(180, i * 3.75);
        const [x2, y2] = point(i % 24 === 0 ? 196 : i % 4 === 0 ? 190 : 186, i * 3.75);
        return (
          <path
            key={i}
            d={`M${x1} ${y1}L${x2} ${y2}`}
            className={i / 4 <= hour ? 'day-dial__tick day-dial__tick--past' : 'day-dial__tick'}
            strokeWidth={i % 4 === 0 ? 2.4 : 1.2}
          />
        );
      })}
      <circle cx="200" cy="200" r="170" className="day-dial__track" />
      {hour > 0 && <path d={arc(170, 0, hour * 15)} className="day-dial__past" />}
      {eventHours.map((at) => {
        const [x, y] = point(170, at * 15);
        return <circle key={at} cx={x} cy={y} r="6" className="day-dial__event" />;
      })}
      <circle cx={nowX} cy={nowY} r="7" className="day-dial__now" />
      <circle cx="200" cy="200" r="118" className="day-dial__spin" />
      {left === null
        ? [20, 110, 200, 290].map((from) => (
          <path key={from} d={arc(142, from, from + 50)} className="day-dial__rest" />
        ))
        : (
          <>
            <circle cx="200" cy="200" r="142" className="day-dial__left-track" />
            {left > 0 && <path d={arc(142, 360 - 360 * left, 360)} className="day-dial__left" />}
          </>
        )}
      <svg x="112" y="112" width="176" height="176" viewBox="0 0 1000 1000" className="day-dial__mark">
        <use href="/assets/logos/alfr3d-mark.svg#mark" />
      </svg>
    </svg>
  );
};

DayDial.propTypes = {
  /** Hours since midnight. */
  hour: PropTypes.number.isRequired,
  eventHours: PropTypes.arrayOf(PropTypes.number),
  /** The share of an hour left before something, or null when nothing is close. */
  left: PropTypes.number,
  label: PropTypes.string.isRequired,
};

export default DayDial;
