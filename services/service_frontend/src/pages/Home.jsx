import { useCallback, useState } from 'react';
import { Link } from 'react-router-dom';
import { Disc3 } from 'lucide-react';
import PropTypes from 'prop-types';
import { useAuth } from '../utils/useAuth';
import { useUiPrefs } from '../utils/useUiPrefs';
import { isSharedScreen } from '../utils/sharedScreen';
import {
  COUNTDOWN_MINUTES, calmDetail, composeHome, describeCards, hourOfDay, replyTo, temperature,
  upcomingEvents, weekday,
} from '../utils/homeCards';
import { useHomeData } from '../hooks/useHomeData';
import { useKanjiToday } from '../hooks/useApi';
import { useNow } from '../hooks/useNow';
import { useNowPlaying } from '../hooks/useNowPlaying';
import { canAnswer, cardKey, useSituationCards } from '../hooks/useSituationCards';
import DayDial from '../components/home/DayDial';
import CardRow, { Undo } from '../components/home/CardRow';
import { CardLink, Feedback, Offer } from '../components/home/CardActions';
import MusicSection from '../components/MusicSection';
import NowPlayingPane from '../components/NowPlayingPane';
import HousePanel, { People } from '../components/home/HousePanel';
import '../components/home/home.css';

const UNDO_MS = 10 * 1000;
const ROWS_SHOWN = 4;
const LONG_TITLE = 48;

const dialLabel = (left, events) => {
  if (left !== null) {
    const minutes = Math.round(left * COUNTDOWN_MINUTES);
    return `The day so far, with ${minutes} minute${minutes === 1 ? '' : 's'} left`;
  }
  if (events.length === 0) return 'The day so far';
  return `The day so far, with ${events.length} thing${events.length === 1 ? '' : 's'} still to come`;
};

const Kanji = ({ vertical = false }) => {
  const { kanjiWisdom } = useUiPrefs();
  const { data } = useKanjiToday(kanjiWisdom);
  if (!kanjiWisdom || !data?.kanji) return null;
  return (
    <p className={vertical ? 'home-kanji home-kanji--vertical' : 'home-kanji'}>
      <span lang="ja">{data.kanji}</span>
      <span className={vertical ? 'sr-only' : 'home-soft'}>{data.meaning}</span>
    </p>
  );
};

Kanji.propTypes = { vertical: PropTypes.bool };

const Home = ({ onSignIn }) => {
  const { user, isAuthenticated } = useAuth();
  const now = useNow();
  const [showAll, setShowAll] = useState(false);
  const flagged = isSharedScreen();
  // A screen nobody signed in to is shared too (service_api/auth/read_gate.py).
  const shared = flagged || !isAuthenticated;
  const {
    users, devices, environment, events, containers, favoriteIds, timezone, unreachable,
  } = useHomeData(user?.id, isAuthenticated);
  const music = useNowPlaying();

  const layOut = (cards) => {
    const items = describeCards(cards, {
      now, timezone, events, users, answerable: (card) => isAuthenticated && canAnswer(card),
    });
    const { lead, rows } = composeHome(items);
    return { lead, rows: showAll ? rows : rows.slice(0, ROWS_SHOWN), more: Math.max(0, rows.length - ROWS_SHOWN) };
  };
  const {
    cards, status, answers, acceptState, feedback, accept, decline, undo, reportTap,
  } = useSituationCards({
    undoMs: UNDO_MS,
    // Only what is drawn counts as shown, so a line behind "Show more" is not reported yet.
    select: (all) => {
      const { lead, rows } = layOut(all);
      return [lead, ...rows].filter(Boolean).map((item) => item.card);
    },
  });
  const actions = { accept, decline, undo, feedback, reportTap };
  const { lead, rows, more } = layOut(cards);

  const [leadOptions, setLeadOptions] = useState(null); // the key whose options are open
  const toggleLeadOptions = useCallback((key) => setLeadOptions((was) => (was === key ? null : key)), []);

  const people = (users || []).filter((person) => person.state === 'online');
  const today = upcomingEvents(events, now, timezone);
  const minutesLeft = lead?.countdownTo ? (lead.countdownTo - now) / 60000 : null;
  const left = minutesLeft !== null && minutesLeft <= COUNTDOWN_MINUTES
    ? Math.max(0, minutesLeft / COUNTDOWN_MINUTES)
    : null;

  const answer = lead ? answers[lead.key] : null;
  const offline = unreachable && status !== 'ready';
  let title;
  let detail;
  if (offline) {
    title = 'I can’t reach the house right now.';
    detail = 'Check that the Alfr3d box is on and that you are on the same network.';
  } else if (status === 'loading') {
    title = '';
    detail = '';
  } else if (answer) {
    title = replyTo(answer);
    detail = answer.canUndo ? 'Changed your mind?' : '';
  } else if (lead) {
    ({ title, detail } = lead);
  } else if (status === 'failed') {
    title = 'I can’t tell what needs you right now.';
    detail = 'I will keep trying.';
  } else {
    title = 'Nothing needs you right now.';
    detail = calmDetail({ events, now, timezone, weather: environment });
  }
  const calm = !lead && !offline;
  const playing = music.isOpen && !offline;
  const pane = playing && (
    <NowPlayingPane
      item={music.track}
      isPlaying={music.isPlaying}
      progressMs={music.progress}
      showControls={!shared && user.role !== 'guest'}
      onControl={music.control}
      onSeek={music.seek}
    />
  );

  return (
    <div className={`home ${calm ? 'home--calm' : ''} ${shared ? 'home--shared' : ''} ${playing ? 'home--music' : ''}`}>
      <main className="home-main" aria-busy={status === 'loading'}>
        <DayDial
          hour={hourOfDay(now, timezone)}
          eventHours={today.map((event) => hourOfDay(event.start, timezone))}
          left={left}
          label={dialLabel(left, today)}
        />
        {shared && !offline && (
          <div className="home-strip">
            <People people={people} />
            <span className="home-soft">
              {[weekday(now, timezone), temperature(environment) && `${temperature(environment)} outside`]
                .filter(Boolean).join(', ')}
            </span>
          </div>
        )}
        <div className="home-say">
          {title && (
            <h1 className={title.length > LONG_TITLE ? 'home-title home-title--long' : 'home-title'}>
              {answer ? <span role="status">{title}</span> : title}
            </h1>
          )}
          {detail && !lead?.answerElsewhere && <p className="home-detail">{detail}</p>}
          {!answer && lead?.answerElsewhere && (
            <p className="home-detail">
              Answer from your own phone
              {flagged ? '.' : (
                <>, or <button type="button" className="home-link" onClick={onSignIn}>sign in here</button>.</>
              )}
            </p>
          )}
          <div className="home-do">
            {offline && (
              <button type="button" className="home-btn home-btn--lead" onClick={() => window.location.reload()}>
                Try again
              </button>
            )}
            {answer && <Undo answer={answer} onUndo={undo} />}
            {!answer && lead?.canAccept && (
              <Offer
                lead
                item={lead}
                sending={acceptState[lead.key] === 'sending'}
                failed={acceptState[lead.key] === 'failed'}
                onAccept={accept}
                onDecline={decline}
              />
            )}
            {!answer && lead?.link && (
              <CardLink
                link={lead.link}
                className="home-btn home-btn--lead"
                onOpen={() => reportTap(lead.card, lead.link.tapDetail || lead.link.label.toLowerCase())}
              />
            )}
            {!answer && lead?.answerable && !lead.canAccept && !lead.card.urgent && (
              <button
                type="button"
                className="home-btn home-btn--quiet"
                aria-expanded={leadOptions === lead.key}
                onClick={() => toggleLeadOptions(lead.key)}
              >
                Options
              </button>
            )}
          </div>
          {!answer && lead && leadOptions === lead.key && <Feedback item={lead} onFeedback={feedback} />}
        </div>

        {rows.length > 0 && !offline && (
          <ul className="home-rows" aria-label="Also">
            {rows.map((item) => (
              <CardRow
                key={item.key}
                item={item}
                answer={answers[cardKey(item.card)]}
                acceptState={acceptState[item.key]}
                actions={actions}
              />
            ))}
          </ul>
        )}
        {more > 0 && !offline && (
          <button type="button" className="home-btn home-btn--quiet home-more" onClick={() => setShowAll((was) => !was)}>
            {showAll ? 'Show fewer' : `Show ${more} more`}
          </button>
        )}
        {playing && (
          <section aria-label="Music" className="home-music">
            {shared ? pane : (
              <MusicSection
                icon={Disc3}
                title={music.deviceName ? `Now Playing on ${music.deviceName}` : 'Now Playing'}
              >
                {pane}
                {music.failed && <p role="alert" className="home-alert">That did not work. Try again.</p>}
              </MusicSection>
            )}
          </section>
        )}
        {(calm || shared) && status !== 'loading' && <Kanji vertical={shared} />}
        {flagged && <Link to="/profile" className="home-settings">Screen settings</Link>}
      </main>
      {!shared && !offline && (
        <HousePanel
          people={people}
          devices={devices}
          favoriteIds={favoriteIds}
          containers={containers}
          canControl={user.role !== 'guest'}
        />
      )}
    </div>
  );
};

Home.propTypes = { onSignIn: PropTypes.func.isRequired };

export default Home;
