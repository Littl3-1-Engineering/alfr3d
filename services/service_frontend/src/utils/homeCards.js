// What the home page says. The SA engine sends cards; the home page speaks one sentence and lists
// the rest, so each card is turned into words, a next step and whether it needs an answer now.
import { cardKey, canAccept } from '../hooks/useSituationCards';

// How close something has to be before it is the sentence rather than a line under it. An hour is
// also what the ring inside the day dial counts down.
export const COUNTDOWN_MINUTES = 60;
const EVENT_SOON_MINUTES = 30;

const MAIL_URL = 'https://mail.google.com/';
const DEVICES_PATH = '/domain?tab=devices';
const SYSTEM_PATH = '/matrix?tab=system';

const zone = (timezone) => (typeof timezone === 'string' && timezone ? { timeZone: timezone } : {});

const withZone = (timezone, format) => {
  try {
    return format(zone(timezone));
  } catch {
    return format({}); // a zone name this browser doesn't know
  }
};

/** "8:10 AM" or "08:10", the way this browser's language writes it, on the house's clock. */
export const clock = (date, timezone) =>
  withZone(timezone, (tz) => date.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit', ...tz }));

/** The same without "AM": for something within the hour, where there is nothing to mix up. */
const clockSoon = (date, timezone) =>
  withZone(timezone, (tz) =>
    new Intl.DateTimeFormat([], { hour: 'numeric', minute: '2-digit', ...tz })
      .formatToParts(date)
      .filter((part) => part.type !== 'dayPeriod')
      .map((part) => part.value)
      .join('')
      .trim());

export const weekday = (date, timezone) =>
  withZone(timezone, (tz) => date.toLocaleDateString([], { weekday: 'long', ...tz }));

/** Hours since the house's midnight, 0 to 24. */
export const hourOfDay = (date, timezone) => {
  const parts = withZone(timezone, (tz) =>
    new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit', hourCycle: 'h23', ...tz })
      .formatToParts(date));
  const part = (type) => Number(parts.find((p) => p.type === type).value);
  return part('hour') + part('minute') / 60;
};

const dayKey = (date, timezone) =>
  withZone(timezone, (tz) => date.toLocaleDateString('en-CA', tz));

export const capitalize = (text) => {
  const word = String(text || '');
  return word.charAt(0).toUpperCase() + word.slice(1);
};

const sentence = (text) => {
  const trimmed = capitalize(String(text || '').trim());
  return !trimmed || /[.?!]$/.test(trimmed) ? trimmed : `${trimmed}.`;
};

const count = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;

/** "21°", with a real minus sign, or '' when there is no reading. */
export const degrees = (value) => {
  const number = value === null || value === undefined || value === '' ? NaN : Math.round(Number(value));
  return Number.isFinite(number) ? `${number < 0 ? '−' : ''}${Math.abs(number)}°` : '';
};

const minutesUntil = (date, now) => Math.round((date - now) / 60000);

const parseDate = (iso) => {
  const date = iso ? new Date(iso) : null;
  return date && !Number.isNaN(date.getTime()) ? date : null;
};

const httpsUrl = (url) => (/^https:\/\//i.test(url || '') ? url : null);

/** Today's calendar entries that have not started yet, soonest first. */
export const upcomingEvents = (events, now, timezone) =>
  (events || [])
    .map((event) => ({ ...event, start: parseDate(event.start_time) }))
    .filter((event) => event.start && event.start > now
      && dayKey(event.start, timezone) === dayKey(now, timezone))
    .sort((a, b) => a.start - b.start);

// --- One writer per kind of card -----------------------------------------------------------------
// Each returns { title, detail?, needsYou?, countdownTo?, link? }. `link` is { label, to } inside the
// app or { label, href } outside it.

const travel = (card, { now, timezone, events }) => {
  const leaveBy = parseDate(card.data?.leave_by);
  if (!leaveBy) return null;
  const what = card.content.replace(/^Leave by .*? for /, '');
  const left = minutesUntil(leaveBy, now);
  const drive = `It is about ${count(card.data.duration_minutes, 'minute')} by car.`;
  const address = (events || []).find((event) => event.title === what && event.address)?.address;
  const at = left <= COUNTDOWN_MINUTES ? clockSoon(leaveBy, timezone) : clock(leaveBy, timezone);
  return {
    title: left < 0 ? `Time to go. You were leaving at ${at} for ${what}.` : `Leave by ${at} for ${what}.`,
    detail: left > 0 && left <= COUNTDOWN_MINUTES ? `You have ${count(left, 'minute')}. ${drive}` : drive,
    needsYou: left <= COUNTDOWN_MINUTES,
    countdownTo: leaveBy,
    link: address && {
      label: 'Show the route',
      href: `https://www.google.com/maps/dir/?api=1&destination=${encodeURIComponent(address)}`,
    },
  };
};

const startsIn = (minutes) => (minutes > 0 ? `starts in ${count(minutes, 'minute')}` : 'is starting now');

const calendarEvent = (card, { now, timezone }) => {
  const start = parseDate(card.data?.start_time);
  if (!start) return null;
  const left = minutesUntil(start, now);
  const soon = left <= EVENT_SOON_MINUTES;
  return {
    title: soon
      ? `${capitalize(card.data.title)} ${startsIn(left)}.`
      : sentence(`${card.data.title} is at ${clock(start, timezone)}`),
    needsYou: soon,
    countdownTo: start,
  };
};

const call = (card, { now }) => {
  const start = parseDate(card.data?.start_time);
  if (!start) return null;
  const url = httpsUrl(card.conference_uri);
  return {
    title: `${capitalize(card.data.title)} ${startsIn(minutesUntil(start, now))}.`,
    detail: card.dnd_active ? 'Do Not Disturb is already on.' : 'Find a quiet spot.',
    needsYou: true,
    countdownTo: start,
    link: url && { label: 'Join the call', href: url },
  };
};

const recommendation = (card, { answerable }) => {
  const label = card.data?.accept_label || '';
  const names = card.content.startsWith(`${label} `)
    ? card.content.slice(label.length + 1).replace(/\?$/, '')
    : null;
  const actions = card.data?.actions || [];
  if (!answerable && names && actions.length > 0) {
    // On a screen that cannot answer, a question would be a dead end: say what is true instead.
    const are = actions.length > 1 ? 'are' : 'is';
    return {
      title: card.data.action_type === 'switch_on' || actions[0].command === 'turn_on'
        ? `${names} ${are} usually on by now.`
        : `${names} ${are} still on.`,
      needsYou: true,
      answerElsewhere: true,
    };
  }
  const because = card.data?.because?.[0];
  const reason = actions.length === 1 && names && because?.startsWith(`${names}: `)
    ? because.slice(names.length + 2)
    : because;
  return { title: sentence(card.content), detail: sentence(reason), needsYou: true };
};

const guestStay = (card, { answerable, users }) => {
  if (!card.entity_name) return null;
  const name = capitalize(card.entity_name);
  const days = count(Math.floor(card.data?.days_continuous ?? 0), 'day');
  // The guest may be reading a shared screen, so it only says something kind there.
  if (!answerable) return { title: `${name} has been with us ${days}.` };
  const guest = (users || []).find((user) => user.name === card.entity_name);
  return {
    title: `${name} has been here ${days}.`,
    detail: 'Time to make them a resident?',
    // Where it is acted on; quiet, because it is an owner's decision and there is no hurry.
    link: guest && { quiet: true, label: `Open ${name}'s page`, to: `/domain?tab=personnel&userId=${guest.id}` },
  };
};

const email = (card) => {
  const match = /^Unread Email - From: (.*?), Subject: (.*) \| Total Unread: (\d+)$/s.exec(card.content || '');
  if (!match) return null;
  const sender = match[1].replace(/\s*<[^>]*>\s*$/, '').replace(/^"|"$/g, '') || match[1];
  const unread = Number(match[3]);
  return {
    title: `New mail from ${sender}.`,
    detail: `${sentence(match[2])}${unread > 1 ? ` ${unread} unread in all.` : ''}`,
    link: { label: 'Open', href: MAIL_URL },
  };
};

const household = (card) => {
  if (!card.unknown_count) return null;
  return {
    title: `${count(card.unknown_count, 'device')} on the network ${card.unknown_count === 1 ? 'is' : 'are'} new to me.`,
    detail: 'If you know it, tell me whose it is.',
    needsYou: true,
    link: { label: 'See the devices', to: DEVICES_PATH },
  };
};

const outage = (card) => {
  const [who, impact] = (card.content || '').split(' — ');
  const names = who.replace(/ unreachable$/, '');
  const several = (card.data?.unreachable?.length ?? 1) > 1;
  return {
    title: `${names} ${several ? 'are' : 'is'} not answering.`,
    detail: sentence(impact),
    needsYou: true,
    link: { label: 'See the system', to: SYSTEM_PATH },
  };
};

const disk = (card) => {
  const critical = card.data?.level === 'critical';
  return {
    title: critical ? 'The server is almost out of disk space.' : 'The server is running low on disk space.',
    detail: sentence((card.content || '').replace(/^Disk space .*?low: /, '')),
    needsYou: critical,
    link: { label: 'See the system', to: SYSTEM_PATH },
  };
};

const backup = (card) => ({
  title: 'The daily backup is overdue.',
  detail: sentence((card.content || '').replace(/^Database backup .*?overdue: /, '')),
  needsYou: card.data?.level === 'critical',
  link: { label: 'See the system', to: SYSTEM_PATH },
});

/** "A", "A and B", or "A, B and 7 more": a sentence has room for a few names, never a whole house. */
const NAMES_SAID = 3;
const listed = (names) => {
  if (names.length === 1) return names[0];
  const said = names.slice(0, names.length > NAMES_SAID ? NAMES_SAID - 1 : -1);
  const rest = names.length - said.length;
  return `${said.join(', ')} and ${rest > 1 ? `${rest} more` : names[names.length - 1]}`;
};

const emptyHouse = (card) => {
  const names = card.data?.smarthome_device_names;
  if (!names?.length) return null;
  return {
    title: `${listed(names)} ${names.length > 1 ? 'are' : 'is'} still on.`,
    detail: 'The house looks empty.',
    needsYou: true,
  };
};

const rain = (card) => ({
  title: `Rain is likely in the next ${count(card.data?.hours_ahead ?? 6, 'hour')}.`,
  detail: 'Take an umbrella.',
});

const gathering = (card) => ({
  ...plain(card),
  link: httpsUrl(card.playlist_url) && {
    label: 'Open playlist', href: card.playlist_url, tapDetail: 'open playlist',
  },
});

/** Any other card: its own words, split where the engine writes a dash. */
const plain = (card) => {
  const [title, ...rest] = String(card.content || '').split(/ (?:—|--) /);
  return { title: sentence(title), detail: sentence(rest.join(', ')), needsYou: Boolean(card.urgent) };
};

const WRITERS = {
  travel,
  event: calendarEvent,
  focus_needed: call,
  recommendation,
  guest_overstay_advisory: guestStay,
  email,
  household_composition: household,
  system_health: outage,
  disk_health: disk,
  backup_health: backup,
  empty_house_still_on: emptyHouse,
  weather_advisory: rain,
  music: gathering,
};

// What the page already shows another way: the clock on the dial, the weather and the mood in the
// calm sentence, who is home and what is playing beside it.
const isAmbient = (card) =>
  ['time', 'weather', 'mood'].includes(card.mode)
  || card.rule_id === 'now_playing' || Boolean(card.track_title)
  || (card.mode === 'household_composition' && !card.unknown_count)
  || !card.content;

const rank = (card) => [card.urgent ? 0 : 1, card.position ?? card.priority ?? 9];

/**
 * The cards worth words, in order, each as { key, card, title, detail, needsYou, countdownTo, link,
 * canAccept, answerable }.
 * @param {object} context - { now, timezone, events, users, answerable: (card) => boolean }
 */
export const describeCards = (cards, context) => {
  // A drive to an event already says when the event is.
  const driving = cards.some((card) => card.mode === 'travel' && card.data?.leave_by);
  return cards
    .filter((card) => !isAmbient(card) && !(driving && card.mode === 'event'))
    .sort((a, b) => {
      const [x, y] = [rank(a), rank(b)];
      return x[0] - y[0] || x[1] - y[1];
    })
    .map((card) => {
      const answerable = context.answerable(card);
      const words = WRITERS[card.mode]?.(card, { ...context, answerable }) || plain(card);
      return {
        detail: '',
        ...words,
        needsYou: Boolean(words.needsYou),
        // Everything a link leads to needs a signed-in person.
        link: (answerable && words.link) || null,
        key: cardKey(card),
        card,
        answerable,
        canAccept: answerable && canAccept(card),
      };
    });
};

/** The sentence and the lines under it. `lead` is null when nothing needs anybody. */
export const composeHome = (items) => {
  const lead = items.find((item) => item.needsYou) || null;
  return { lead, rows: items.filter((item) => item !== lead) };
};

/** What the calm page adds: the next thing today, or else the weather. */
export const calmDetail = ({ events, now, timezone, weather }) => {
  const next = upcomingEvents(events, now, timezone)[0];
  if (next) return sentence(`Next is ${next.title} at ${clock(next.start, timezone)}`);
  const outside = temperature(weather);
  if (!outside) return '';
  return `It is ${outside} outside${weather.description ? `, ${weather.description}` : ''}.`;
};

export const temperature = (weather) => degrees(weather?.temperature);

/** What to say once somebody has answered a recommendation. */
export const replyTo = ({ card, action }) => {
  const label = card.data?.accept_label || '';
  const names = card.content.slice(label.length + 1).replace(/\?$/, '');
  if (action !== 'tapped') return `I will leave ${names} as ${card.data.actions.length > 1 ? 'they are' : 'it is'}.`;
  const on = card.data.actions[0].command === 'turn_on';
  return `${names} ${card.data.actions.length > 1 ? 'are' : 'is'} ${on ? 'on' : 'off'}.`;
};
