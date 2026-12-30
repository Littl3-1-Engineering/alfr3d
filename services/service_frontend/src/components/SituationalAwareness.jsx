import { motion, useReducedMotion } from 'framer-motion';
import { useState } from 'react';
import PropTypes from 'prop-types';
import {
  Clock, Thermometer, Mail, Calendar, Music, Smile, PhoneCall, CloudRain, Car, X, ThumbsDown,
  Focus, Repeat, DoorOpen, Lightbulb, Users, Activity, Gauge, PartyPopper, Moon, ServerCrash, HardDrive, Sparkles,
} from 'lucide-react';
import { formatTimeWithTimezone } from '../utils/timeUtils';
import {
  NOT_USEFUL_REASONS, canAccept, canAnswer, cardKey, useSituationCards,
} from '../hooks/useSituationCards';
import HudRing from './HudRing';

// Which cards there are, what has been answered and what gets reported back (SA-1) all live in
// hooks/useSituationCards.js, shared with the home page. This file only draws them.
const SituationalAwareness = ({ timezone = null }) => {
  const reducedMotion = useReducedMotion();
  // The card whose "Not useful" reasons menu is open (its cardKey), if any.
  const [feedbackMenuKey, setFeedbackMenuKey] = useState(null);
  const { cards: visibleCards, acceptState, feedback, accept, reportTap } = useSituationCards();

  const handleFeedback = (card, action, detail) => {
    setFeedbackMenuKey(null);
    feedback(card, action, detail);
  };

  const handleDismiss = (card) => handleFeedback(card, 'dismissed');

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
                  onClick={() => reportTap(card, 'open playlist')}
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
                    onClick={() => accept(card)}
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
