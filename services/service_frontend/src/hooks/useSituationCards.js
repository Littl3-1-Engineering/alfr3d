// The situational-awareness cards: fetching them, answering them, and telling the backend what
// happened to each one (SA-1). Shared by the home page and the classic dashboard's card list, so
// both feed the same learning loop in the same way.
import { useEffect, useRef, useState } from 'react';
import { API_BASE_URL } from '../config';
import socket from '../utils/socket';
import { apiFetch } from '../utils/apiClient';
import { isSharedScreen } from '../utils/sharedScreen';

// No fixed frontend card ceiling. The backend already caps each cycle to its own
// dynamic limit (MAX_DISPLAYS = len(DISPLAY_RULES) in
// service_daemon/alfr3ddaemon.py) and publishes only that slice sorted by
// priority, so the classic dashboard renders -- and reports "shown" to SA-1's feedback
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
export const cardKey = (card) => `${card.rule_id || card.mode}:${card.subject_key || ''}`;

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
export const NOT_USEFUL_REASONS = [
  { value: 'wrong_time', label: 'Wrong time' },
  { value: 'already_knew', label: 'Already knew' },
  { value: 'not_relevant', label: 'Not relevant' },
  { value: 'other', label: 'Other' },
];

// Only a signed-in owner or resident on a screen of their own may answer. A backend that predates
// personal views says nothing about it, and there the buttons stay.
export const canAnswer = (card) => card.can_answer !== false && !isSharedScreen();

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
export const canAccept = (card) => {
  const actions = card.data?.actions;
  return (
    card.mode === 'recommendation' &&
    Array.isArray(actions) &&
    actions.length > 0 &&
    actions.every((action) => action.kind === 'device_control')
  );
};

const INVERSE_COMMAND = { turn_on: 'turn_off', turn_off: 'turn_on' };

/** Whether an accepted recommendation can be taken back by sending the opposite commands. */
const canReverse = (card) => card.data.actions.every((action) => action.command in INVERSE_COMMAND);

const RETRY_MS = 30 * 1000;

const everything = (cards) => cards;

/**
 * @param {object} [options]
 * @param {(cards: object[]) => object[]} [options.select] - which of the cards are actually drawn.
 *   Only those are reported as shown. Defaults to all of them.
 * @param {number} [options.undoMs] - how long an answer to a recommendation can be undone. The
 *   answer is reported only when that time is up, so one that was undone teaches Alfr3d nothing.
 *   0 reports it at once.
 */
export const useSituationCards = ({ select = everything, undoMs = 0 } = {}) => {
  const [saData, setSaData] = useState([]);
  // 'loading' until the first answer, then 'ready' or 'failed'.
  const [status, setStatus] = useState('loading');
  const [dismissedKeys, setDismissedKeys] = useState(() => new Set());
  // Accepts in progress or failed: cardKey -> 'sending' | 'failed'.
  const [acceptState, setAcceptState] = useState({});
  // Answers that can still be undone: cardKey -> { card, action, detail, state }.
  const [answers, setAnswers] = useState({});
  const answerTimers = useRef(new Map()); // cardKey -> { timer, card, action, detail, report }
  // key -> { id, card, visibleMs, since }: the displays in progress (see the impression note above).
  const impressions = useRef(new Map());
  // The payload whose cards have been reported as shown, and which of them.
  const reported = useRef({ batch: null, keys: new Set() });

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
      setStatus('ready');
      setDismissedKeys((prev) => new Set([...prev].filter((key) => sent.has(key))));
    };

    // A card list that already arrived over the socket outlives a failed first fetch.
    let retry;
    const failed = () => {
      setStatus((prev) => (prev === 'ready' ? prev : 'failed'));
      clearTimeout(retry);
      retry = setTimeout(fetchSA, RETRY_MS);
    };

    const fetchSA = async () => {
      try {
        const response = await apiFetch(`${API_BASE_URL}/api/situational-awareness`);
        if (response.ok) {
          const data = await response.json();
          receive(data);
        } else {
          failed();
        }
      } catch (error) {
        console.error('Failed to fetch SA:', error);
        failed();
      }
    };

    fetchSA();

    socket.on('situational_awareness', receive);

    return () => {
      clearTimeout(retry);
      socket.off('situational_awareness', receive);
    };
  }, []);

  // An answer that can still be undone keeps its card, even once the backend has dropped it.
  const sentKeys = new Set(saData.map(cardKey));
  const visibleCards = [
    ...saData.filter((card) => !dismissedKeys.has(cardKey(card))),
    ...Object.values(answers).map((answer) => answer.card).filter((card) => !sentKeys.has(cardKey(card))),
  ];
  const drawnCards = select(visibleCards);
  const drawnKeys = drawnCards.map(cardKey).join('|');

  // Start a display for each card that is now on screen and end the ones that are not (left the
  // payload, or dismissed). Declared before the "shown" effect so that one can link its row to the
  // display it belongs to.
  useEffect(() => {
    const onScreen = new Map(drawnCards.map((card) => [cardKey(card), card]));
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
  }, [saData, drawnKeys]);

  const impressionIdFor = (card) => {
    const imp = impressions.current.get(cardKey(card));
    return imp ? { impression_id: imp.id } : {};
  };

  // "shown" is reported by the consumer, never assumed by the daemon (SA-1). Fires
  // once per card per broadcast, not once per identity ever -- decide_displays()'s
  // repetition damping needs one "shown" row per cycle a card is genuinely
  // displayed, so re-showing the same identity next cycle must report again, not
  // dedupe against a past cycle. `reported` holds the payload (the `saData` array reference only
  // changes on a genuine new fetch/socket push) and what was reported for it, so a card that comes
  // into view later in the cycle is reported once, then.
  // Deliberately independent of local dismiss state -- a card the backend sent this
  // cycle was shown regardless of what the user does with it after.
  useEffect(() => {
    if (reported.current.batch !== saData) reported.current = { batch: saData, keys: new Set() };
    const { keys } = reported.current;
    const drawn = new Set(drawnCards.map(cardKey));
    saData.forEach((card) => {
      const key = cardKey(card);
      if (keys.has(key) || !(drawn.has(key) || dismissedKeys.has(key))) return;
      keys.add(key);
      reportCardInteraction(card, 'shown', impressionIdFor(card));
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [saData, drawnKeys]);

  // Every feedback action reports against the card's current display and hides it at once,
  // without waiting for the next server push.
  const feedback = (card, action, detail) => {
    reportCardInteraction(card, action, {
      ...impressionIdFor(card),
      ...(detail ? { detail } : {}),
    });
    setDismissedKeys((prev) => new Set(prev).add(cardKey(card)));
  };

  const forgetAnswer = (key) => {
    clearTimeout(answerTimers.current.get(key)?.timer);
    answerTimers.current.delete(key);
    setAnswers((prev) => {
      const next = { ...prev };
      delete next[key];
      return next;
    });
  };

  // Reports the answer now, or holds it for `undoMs` so that it can be taken back.
  const answer = (card, action, detail) => {
    if (!undoMs) {
      feedback(card, action, detail);
      return;
    }
    const key = cardKey(card);
    const commit = () => {
      forgetAnswer(key);
      feedback(card, action, detail);
    };
    const report = { ...impressionIdFor(card), ...(detail ? { detail } : {}) };
    answerTimers.current.set(key, { timer: setTimeout(commit, undoMs), card, action, detail, report });
    const canUndo = action !== 'tapped' || canReverse(card);
    setAnswers((prev) => ({ ...prev, [key]: { card, action, canUndo, state: null } }));
  };

  // Accepting does what the card offers, then reports the yes that raises its confidence. A failed
  // command reports nothing and keeps the card, so it can be tried again.
  const accept = async (card) => {
    const key = cardKey(card);
    setAcceptState((prev) => ({ ...prev, [key]: 'sending' }));
    const done = await performActions(card.data.actions);
    setAcceptState((prev) => ({ ...prev, [key]: done ? undefined : 'failed' }));
    if (done) answer(card, 'tapped', card.data.accept_detail);
  };

  const decline = (card) => answer(card, 'dismissed');

  // Taking an answer back undoes what it did and reports nothing. If the opposite command fails,
  // the answer stands and is reported, because the house is still the way the answer left it.
  const undo = async (card) => {
    const key = cardKey(card);
    const held = answerTimers.current.get(key);
    if (!held) return;
    clearTimeout(held.timer);
    if (held.action === 'tapped') {
      setAnswers((prev) => ({ ...prev, [key]: { ...prev[key], state: 'sending' } }));
      const done = await performActions(
        card.data.actions.map((action) => ({ ...action, command: INVERSE_COMMAND[action.command] }))
      );
      if (!done) {
        setAnswers((prev) => ({ ...prev, [key]: { ...prev[key], state: 'failed' } }));
        answerTimers.current.set(key, {
          ...held,
          timer: setTimeout(() => {
            forgetAnswer(key);
            feedback(card, held.action, held.detail);
          }, undoMs),
        });
        return;
      }
    }
    forgetAnswer(key);
  };

  // Leaving the page is not taking an answer back: report what is still held.
  useEffect(() => {
    const timers = answerTimers.current;
    const reportHeld = () => {
      timers.forEach(({ timer, card, action, report }) => {
        clearTimeout(timer);
        reportCardInteraction(card, action, report);
      });
      timers.clear();
    };
    window.addEventListener('pagehide', reportHeld);
    return () => {
      window.removeEventListener('pagehide', reportHeld);
      reportHeld();
    };
  }, []);

  const reportTap = (card, detail) =>
    reportCardInteraction(card, 'tapped', { ...impressionIdFor(card), detail });

  return {
    cards: visibleCards, status, answers, acceptState, feedback, accept, decline, undo, reportTap,
  };
};
