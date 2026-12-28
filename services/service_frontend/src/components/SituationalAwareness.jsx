import { motion, useReducedMotion } from 'framer-motion';
import { useState, useEffect, useRef } from 'react';
import PropTypes from 'prop-types';
import {
  Clock, Thermometer, Mail, Calendar, Music, Smile, PhoneCall, CloudRain, Car, X, ThumbsDown,
  Focus, Repeat, DoorOpen, Lightbulb, Users, Activity, Gauge, PartyPopper, Moon, ServerCrash, HardDrive, Sparkles,
} from 'lucide-react';
import { API_BASE_URL } from '../config';
import { formatTimeWithTimezone } from '../utils/timeUtils';
import socket from '../utils/socket';
import { apiFetch } from '../utils/apiClient';
import { isSharedScreen } from '../utils/sharedScreen';
import HudRing from './HudRing';

// No fixed frontend card ceiling. The backend already caps each cycle to its own
// dynamic limit (MAX_DISPLAYS = len(DISPLAY_RULES) in
// service_daemon/alfr3ddaemon.py) and publishes only that slice sorted by
// priority, so the dashboard renders -- and reports "shown" to SA-1's feedback
// loop -- exactly the set the backend sent. A hardcoded cap here (formerly 9)
// silently dropped cards the backend deliberately kept once the rule count grew
// past it, and starved SA-1's suppression logic of shown/dismissed telemetry for
// the cards it never rendered.

// A card's real identity (SA-1) is (rule_id, subject_key) -- decide_displays()
// stamps both onto every card it returns. "mode" isn't a reliable identity: two
// different rules (check_gatherings/"music" and check_now_playing/"now_playing")
// both stamp "mode": "music". Falls back to `mode` alone for a card from a
// backend that predates this stamping (or the initial pre-cycle GET) so
// reporting still has *something* to key on rather than throwing.
const cardKey = (card) => `${card.rule_id || card.mode}:${card.subject_key || ''}`;

// A card display is one "impression" (SA-1 capture): it starts when the card first appears in the
// payload and ends when it leaves it, is dismissed, or the page goes away. `shown` is reported
// every refresh and says nothing about how long a card was actually on screen, so the end of a
// display also reports one `impression` row carrying the visible time. Time while the tab is
// hidden does not count, and a display under MIN_IMPRESSION_MS was never really seen, so it is
// not reported.
const SURFACE = 'web';
const MIN_IMPRESSION_MS = 1000;

const newImpressionId = () =>
  (globalThis.crypto && globalThis.crypto.randomUUID
    ? globalThis.crypto.randomUUID()
    : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`);

const pageVisible = () => typeof document === 'undefined' || document.visibilityState !== 'hidden';

// Card feedback (SA-1). Three explicit actions, none of them a "like":
//   Got it      -> `acked`      acknowledges and clears the card; a mild positive
//   x (swipe)   -> `dismissed`  "seen, no comment"; neutral
//   Not useful  -> `not_useful` the only clearly negative one, with an optional reason in `detail`
// The reasons must match _NOT_USEFUL_REASONS in service_api/routes/context.py.
const NOT_USEFUL_REASONS = [
  { value: 'wrong_time', label: 'Wrong time' },
  { value: 'already_knew', label: 'Already knew' },
  { value: 'not_relevant', label: 'Not relevant' },
  { value: 'other', label: 'Other' },
];

// Only a signed-in owner or resident on a screen of their own may answer. A backend that predates
// personal views says nothing about it, and there the buttons stay.
const canAnswer = (card) => card.can_answer !== false && !isSharedScreen();

const reportCardInteraction = (card, action, extra = {}) => {
  if (!canAnswer(card)) return;
  apiFetch(`${API_BASE_URL}/api/context/card-interaction`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      rule_id: card.rule_id || card.mode,
      subject_key: card.subject_key || '',
      action,
      surface: SURFACE,
      ...extra,
    }),
  }).catch(() => {});
};

// Sends what an accepted recommendation asks for, as this user's own commands. Resolves to true only
// when every one went through; sending them again is harmless, so a failed accept can be retried.
const performActions = async (actions) => {
  const sent = await Promise.all(
    actions.map(async ({ device_id: deviceId, command }) => {
      try {
        const response = await apiFetch(`${API_BASE_URL}/api/iot/devices/${deviceId}/control`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ command }),
        });
        return response.ok;
      } catch {
        return false;
      }
    })
  );
  return sent.every(Boolean);
};

// A recommendation can be accepted only if this client knows how to do everything it asks for.
const canAccept = (card) => {
  const actions = card.data?.actions;
  return (
    card.mode === 'recommendation' &&
    Array.isArray(actions) &&
    actions.length > 0 &&
    actions.every((action) => action.kind === 'device_control')
  );
};

const SituationalAwareness = ({ timezone = null }) => {
  const reducedMotion = useReducedMotion();
  const [saData, setSaData] = useState([]);
  // The card whose "Not useful" reasons menu is open (its cardKey), if any.
  const [feedbackMenuKey, setFeedbackMenuKey] = useState(null);
  const [dismissedKeys, setDismissedKeys] = useState(() => new Set());
  // Accepts in progress or failed: cardKey -> 'sending' | 'failed'.
  const [acceptState, setAcceptState] = useState({});
  // key -> { id, card, visibleMs, since }: the displays in progress (see the impression note above).
  const impressions = useRef(new Map());

  const pauseImpression = (imp) => {
    if (imp.since !== null) {
      imp.visibleMs += Date.now() - imp.since;
      imp.since = null;
    }
  };

  const endImpression = (key) => {
    const imp = impressions.current.get(key);
    if (!imp) return;
    impressions.current.delete(key);
    pauseImpression(imp);
    if (imp.visibleMs >= MIN_IMPRESSION_MS) {
      reportCardInteraction(imp.card, 'impression', {
        impression_id: imp.id,
        visible_ms: Math.round(imp.visibleMs),
      });
    }
  };

  const endAllImpressions = () => {
    [...impressions.current.keys()].forEach(endImpression);
  };

  // The page going away or the tab being hidden ends/pauses every display in progress.
  useEffect(() => {
    const onVisibility = () => {
      impressions.current.forEach((imp) => {
        if (pageVisible()) {
          if (imp.since === null) imp.since = Date.now();
        } else {
          pauseImpression(imp);
        }
      });
    };
    document.addEventListener('visibilitychange', onVisibility);
    window.addEventListener('pagehide', endAllImpressions);
    return () => {
      document.removeEventListener('visibilitychange', onVisibility);
      window.removeEventListener('pagehide', endAllImpressions);
      endAllImpressions();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    // A local dismiss only bridges the moment until the backend drops the card. Once it has,
    // forget it, or a dashboard left open would never show that card again.
    const receive = (data) => {
      const cards = data || [];
      const sent = new Set(cards.map(cardKey));
      setSaData(cards);
      setDismissedKeys((prev) => new Set([...prev].filter((key) => sent.has(key))));
    };

    const fetchSA = async () => {
      try {
        const response = await apiFetch(`${API_BASE_URL}/api/situational-awareness`);
        if (response.ok) {
          const data = await response.json();
          receive(data);
        }
      } catch (error) {
        console.error('Failed to fetch SA:', error);
      }
    };

    fetchSA();

    socket.on('situational_awareness', receive);

    return () => {
      socket.off('situational_awareness');
    };
  }, []);

  // Start a display for each card that is now on screen and end the ones that are not (left the
  // payload, or dismissed). Declared before the "shown" effect so that one can link its row to the
  // display it belongs to.
  useEffect(() => {
    const onScreen = new Map(
      saData.filter((card) => !dismissedKeys.has(cardKey(card))).map((card) => [cardKey(card), card])
    );
    onScreen.forEach((card, key) => {
      if (!impressions.current.has(key)) {
        impressions.current.set(key, {
          id: newImpressionId(),
          card,
          visibleMs: 0,
          since: pageVisible() ? Date.now() : null,
        });
      } else {
        impressions.current.get(key).card = card; // keep the freshest copy of the card
      }
    });
    [...impressions.current.keys()].filter((key) => !onScreen.has(key)).forEach(endImpression);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [saData, dismissedKeys]);

  const impressionIdFor = (card) => {
    const imp = impressions.current.get(cardKey(card));
    return imp ? { impression_id: imp.id } : {};
  };

  // "shown" is reported by the consumer, never assumed by the daemon (SA-1). Fires
  // once per card per broadcast, not once per identity ever -- decide_displays()'s
  // repetition damping needs one "shown" row per cycle a card is genuinely
  // displayed, so re-showing the same identity next cycle must report again, not
  // dedupe against a past cycle. The effect is keyed on the `saData` array
  // reference (only changes on a genuine new fetch/socket push), and the ref just
  // guards against the same identity appearing twice *within* one payload.
  // Deliberately independent of local dismiss state -- a card the backend sent this
  // cycle was shown regardless of what the user does with it after.
  useEffect(() => {
    const reportedThisCycle = new Set();
    saData.forEach((card) => {
      const key = cardKey(card);
      if (reportedThisCycle.has(key)) return;
      reportedThisCycle.add(key);
      reportCardInteraction(card, 'shown', impressionIdFor(card));
    });
  }, [saData]);

  // Every feedback action reports against the card's current display and hides it at once,
  // without waiting for the next server push.
  const handleFeedback = (card, action, detail) => {
    reportCardInteraction(card, action, {
      ...impressionIdFor(card),
      ...(detail ? { detail } : {}),
    });
    setFeedbackMenuKey(null);
    setDismissedKeys((prev) => new Set(prev).add(cardKey(card)));
  };

  const handleDismiss = (card) => handleFeedback(card, 'dismissed');

  // Accepting does what the card offers, then reports the yes that raises its confidence. A failed
  // command reports nothing and keeps the card, so it can be tried again.
  const handleAccept = async (card) => {
    const key = cardKey(card);
    setAcceptState((prev) => ({ ...prev, [key]: 'sending' }));
    const done = await performActions(card.data.actions);
    setAcceptState((prev) => ({ ...prev, [key]: done ? undefined : 'failed' }));
    if (done) handleFeedback(card, 'tapped', card.data.accept_detail);
  };

  const visibleCards = saData.filter((card) => !dismissedKeys.has(cardKey(card)));

  const getIcon = (mode) => {
    switch (mode) {
      case 'time': return <Clock className="text-fui-accent" />;
      case 'weather': return <Thermometer className="text-error" />;
      case 'email': return <Mail className="text-fui-accent" />;
      case 'event': return <Calendar className="text-fui-accent" />;
      case 'music': return <Music className="text-fui-text" />;
      // Ambient context, not an actionable alert -- cyan like the other status cards.
      case 'mood': return <Smile className="text-fui-accent" />;
      // Time-boxed and actionable ("find a quiet spot") -- magenta alert treatment.
      case 'focus_needed': return <PhoneCall className="text-fui-magenta" />;
      // Forward-looking and actionable ("bring an umbrella"), unlike the passive
      // weather readout above -- magenta, and a distinct icon from Thermometer.
      case 'weather_advisory': return <CloudRain className="text-fui-magenta" />;
      // Leave-by guidance is as time-boxed/actionable as focus_needed -- same treatment.
      case 'travel': return <Car className="text-fui-magenta" />;
      // Ambient launcher-focus readout -- cyan status treatment.
      case 'attention_focus': return <Focus className="text-fui-accent" />;
      // "Resume what you were doing" hand-off -- actionable, magenta.
      case 'cross_surface_continuity': return <Repeat className="text-fui-magenta" />;
      // Observation about a person's routine (SA-3) -- deliberately understated, cyan.
      case 'departure_anomaly': return <DoorOpen className="text-fui-accent" />;
      // Something was left on in an empty house -- actionable, magenta.
      case 'empty_house_still_on': return <Lightbulb className="text-fui-magenta" />;
      // Who's home / composition -- ambient, cyan.
      case 'household_composition': return <Users className="text-fui-accent" />;
      // "Today is unusual for the household" (SA-10) -- observation, cyan.
      case 'household_unusual_day': return <Activity className="text-fui-accent" />;
      // Appliance running outside its learned rhythm -- observation, cyan.
      case 'rhythm_break_anomaly': return <Gauge className="text-fui-accent" />;
      // Household hardware (camera, sensor) offline far longer than it ever ordinarily is -- magenta.
      case 'device_health': return <ServerCrash className="text-fui-magenta" />;
      // Party-night energy advisory -- actionable, magenta.
      case 'party_advisory': return <PartyPopper className="text-fui-magenta" />;
      // Late-hour wind-down nudge -- ambient evening, cyan.
      case 'wind_down_signal': return <Moon className="text-fui-accent" />;
      // An integration is unreachable -- urgent, magenta, never dismissible.
      case 'system_health': return <ServerCrash className="text-fui-magenta" />;
      // Disk or lake running out of room -- magenta like system_health, urgent only when critical.
      case 'disk_health': return <HardDrive className="text-fui-magenta" />;
      // Daily DB backup overdue -- same family as disk_health.
      case 'backup_health': return <HardDrive className="text-fui-magenta" />;
      // Something the household is probably about to do, for one tap -- actionable, magenta.
      case 'recommendation': return <Sparkles className="text-fui-magenta" />;
      default: return <Thermometer className="text-error" />;
    }
  };

  return (
    <div className="space-y-4">
      {visibleCards.length > 0 ? (
        visibleCards.map((card, index) => (
          <motion.div
            key={cardKey(card)}
            initial={reducedMotion ? false : { opacity: 0, y: 20 }}
            animate={{ opacity: 1, y: 0 }}
            transition={reducedMotion ? { duration: 0 } : { delay: index * 0.1 }}
            className="relative flex items-center space-x-3 p-2 border border-fui-border/30 hover:border-fui-accent/50 transition-colors duration-200"
          >
            <div className="w-6 h-6 flex items-center justify-center flex-shrink-0">{getIcon(card.mode)}</div>
            <div className="min-w-0 flex-1">
              <p className="text-sm text-fui-text/60 font-mono uppercase">[{card.mode || 'STATUS'}]</p>
              <p className="text-lg font-mono text-fui-text break-words">{card.mode === 'time' ? formatTimeWithTimezone(card.content, timezone) : (card.content || 'NO DATA')}</p>
              {card.mode === 'music' && card.playlist_name && (
                <a
                  href={card.playlist_url || undefined}
                  target="_blank"
                  rel="noreferrer"
                  onClick={() => reportCardInteraction(card, 'tapped', { ...impressionIdFor(card), detail: 'open playlist' })}
                  className="flex items-center space-x-2 mt-1 text-xs font-mono text-fui-accent hover:underline min-w-0"
                >
                  {card.playlist_image && (
                    <img src={card.playlist_image} alt="" className="w-6 h-6 object-cover flex-shrink-0" />
                  )}
                  <span className="break-words min-w-0">▶ {card.playlist_name}</span>
                </a>
              )}
              {card.mode === 'music' && card.track_title && (
                <p className="mt-1 text-xs font-mono text-fui-text/80 break-words">
                  ♪ {card.track_title}{card.track_artist ? ` — ${card.track_artist}` : ''}
                </p>
              )}
              {canAnswer(card) && canAccept(card) && (
                <div className="mt-1 flex items-center space-x-3 text-xs font-mono">
                  <button
                    type="button"
                    disabled={acceptState[cardKey(card)] === 'sending'}
                    onClick={() => handleAccept(card)}
                    className="px-3 py-1 border border-fui-accent text-fui-accent hover:bg-fui-accent/10 disabled:opacity-50 transition-colors duration-200"
                  >
                    {card.data.accept_label}
                  </button>
                  <span className="text-fui-text/60" title={(card.data.because || []).join('\n')}>
                    {Math.round(card.data.confidence * 100)}% sure
                  </span>
                  {acceptState[cardKey(card)] === 'failed' && (
                    <span role="alert" className="text-error">Didn&apos;t work. Try again.</span>
                  )}
                </div>
              )}
              <p className="text-xs text-fui-text/60 font-mono">PRIO: {card.priority || 4}</p>
            </div>
            {!card.urgent && canAnswer(card) && (
              <div className="flex items-center space-x-1 flex-shrink-0">
                {/* A recommendation is answered with accept or dismiss; "got it" would be neither. */}
                {card.mode !== 'recommendation' && (
                  <HudRing
                    shape="compass"
                    size={22}
                    label="Got it"
                    onClick={() => handleFeedback(card, 'acked')}
                  />
                )}
                <button
                  type="button"
                  aria-label="Not useful"
                  aria-expanded={feedbackMenuKey === cardKey(card)}
                  onClick={() =>
                    setFeedbackMenuKey((open) => (open === cardKey(card) ? null : cardKey(card)))
                  }
                  className="w-6 h-6 flex items-center justify-center text-fui-text/40 hover:text-fui-text transition-colors duration-200"
                >
                  <ThumbsDown size={14} />
                </button>
                <button
                  type="button"
                  aria-label="Dismiss card"
                  onClick={() => handleDismiss(card)}
                  className="w-6 h-6 flex items-center justify-center text-fui-text/40 hover:text-fui-text transition-colors duration-200"
                >
                  <X size={16} />
                </button>
              </div>
            )}
            {!card.urgent && canAnswer(card) && feedbackMenuKey === cardKey(card) && (
              <div
                role="menu"
                aria-label="Why was this not useful?"
                className="absolute right-2 top-full z-10 mt-1 flex flex-col border border-fui-border/50 bg-fui-bg font-mono text-xs"
              >
                {NOT_USEFUL_REASONS.map(({ value, label }) => (
                  <button
                    key={value}
                    type="button"
                    role="menuitem"
                    onClick={() => handleFeedback(card, 'not_useful', value)}
                    className="px-3 py-1 text-left text-fui-text/80 hover:bg-fui-accent/10"
                  >
                    {label}
                  </button>
                ))}
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => handleFeedback(card, 'not_useful')}
                  className="px-3 py-1 text-left text-fui-text/60 hover:bg-fui-accent/10"
                >
                  No reason
                </button>
              </div>
            )}
          </motion.div>
        ))
      ) : (
        <motion.div
          initial={{ opacity: 0, y: 20 }}
          animate={{ opacity: 1, y: 0 }}
           className="flex items-center space-x-3 p-2 border border-fui-border/30"
        >
          <div className="w-6 h-6 flex items-center justify-center flex-shrink-0"><Thermometer className="text-error" /></div>
          <div>
            <p className="text-sm text-fui-text/60 font-mono">[ LOADING ]</p>
            <p className="text-lg font-mono text-fui-text">FETCHING DATA...</p>
          </div>
        </motion.div>
      )}
    </div>
  );
};

SituationalAwareness.propTypes = {
  timezone: PropTypes.string,
};

export default SituationalAwareness;
