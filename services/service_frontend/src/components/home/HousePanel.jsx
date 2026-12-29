import { useState } from 'react';
import { Link } from 'react-router-dom';
import { Pause } from 'lucide-react';
import PropTypes from 'prop-types';
import { API_BASE_URL } from '../../config';
import { apiFetch } from '../../utils/apiClient';
import { capitalize } from '../../utils/homeCards';
import { houseLines, systemSentence } from '../../utils/homeRooms';

const post = async (path, body) => {
  try {
    const response = await apiFetch(`${API_BASE_URL}${path}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {}),
    });
    return response.ok;
  } catch {
    return false;
  }
};

export const People = ({ people }) => (
  <ul aria-label="At home" className="home-people">
    {people.map((person) => (
      <li key={person.id}>
        <span aria-hidden="true" className="home-initial">{capitalize(person.name).charAt(0)}</span>
        {capitalize(person.name)}
      </li>
    ))}
  </ul>
);

People.propTypes = { people: PropTypes.array.isRequired };

const HouseLine = ({ line, canControl }) => {
  // What was asked for, until the house reports it. `against` is the reading it was asked over: any
  // new reading wins.
  const [asked, setAsked] = useState(null);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  if (asked && asked.against !== line.text) setAsked(null);
  const on = asked ? asked.on : line.on;

  const flip = async () => {
    const next = !on;
    setAsked({ on: next, against: line.text });
    setBusy(true);
    setFailed(false);
    const command = next ? 'turn_on' : 'turn_off';
    const done = await Promise.all(line.targets.map((id) => post(`/api/iot/devices/${id}/control`, { command })));
    setBusy(false);
    if (!done.every(Boolean)) {
      setAsked(asked); // back to what it was before this press
      setFailed(true);
    }
  };

  return (
    <li className="home-line">
      <span className="home-line__text">
        <span className="home-line__name">{line.name}</span>
        {failed
          ? <span role="alert" className="home-alert">That did not work. Try again.</span>
          : <span className="home-line__state">{line.text}</span>}
      </span>
      {canControl && line.targets.length > 0 && (
        <button
          type="button"
          role="switch"
          aria-checked={on}
          aria-label={line.switchLabel}
          disabled={busy}
          onClick={flip}
          className="home-switch"
        >
          <span aria-hidden="true" />
        </button>
      )}
    </li>
  );
};

HouseLine.propTypes = { line: PropTypes.object.isRequired, canControl: PropTypes.bool.isRequired };

const MusicLine = ({ music, canControl }) => {
  const [failed, setFailed] = useState(false);
  // Spotify's own word comes a little later, and takes this line away.
  const [paused, setPaused] = useState(false);
  const { track, deviceName } = music;
  const where = [track.artists?.join(', '), deviceName && `on ${deviceName}`].filter(Boolean).join(', ');
  return (
    <div className="home-line">
      <span className="home-line__text">
        <span className="home-line__name">{track.name}</span>
        {failed
          ? <span role="alert" className="home-alert">That did not work. Try again.</span>
          : <span className="home-line__state">{paused ? 'Paused' : where}</span>}
      </span>
      {canControl && !paused && (
        <button
          type="button"
          aria-label="Pause the music"
          className="home-btn home-btn--icon"
          onClick={async () => {
            const done = await post('/api/music/spotify/pause');
            setPaused(done);
            setFailed(!done);
          }}
        >
          <Pause aria-hidden="true" size={18} />
        </button>
      )}
    </div>
  );
};

MusicLine.propTypes = { music: PropTypes.object.isRequired, canControl: PropTypes.bool.isRequired };

const HousePanel = ({ people, devices, favoriteIds, music, containers, canControl }) => {
  const { lines, hidden } = houseLines(devices, favoriteIds);
  return (
    <aside aria-labelledby="home-house" className="home-house">
      <h2 id="home-house">The house</h2>
      {people.length > 0 ? <People people={people} /> : <p className="home-soft">Nobody is home.</p>}
      {lines.length > 0 && (
        <ul className="home-lines">
          {lines.map((line) => <HouseLine key={line.key} line={line} canControl={canControl} />)}
        </ul>
      )}
      {music.isPlaying && <MusicLine key={music.track.id} music={music} canControl={canControl} />}
      <p className="home-house__foot">
        {hidden > 0 && <Link to="/domain?tab=devices">{`See ${hidden} more in House`}</Link>}
        <span>
          {systemSentence(containers)} <Link to="/matrix?tab=system">See the system</Link>
        </span>
      </p>
    </aside>
  );
};

HousePanel.propTypes = {
  people: PropTypes.array.isRequired,
  devices: PropTypes.array,
  favoriteIds: PropTypes.array,
  music: PropTypes.object.isRequired,
  containers: PropTypes.array,
  canControl: PropTypes.bool.isRequired,
};

export default HousePanel;
