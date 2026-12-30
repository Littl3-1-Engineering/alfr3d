import { useState } from 'react';
import { Link } from 'react-router-dom';
import PropTypes from 'prop-types';
import { NOT_USEFUL_REASONS } from '../../hooks/useSituationCards';

/** A card's link, inside the app or out of it. */
export const CardLink = ({ link, className, onOpen = undefined }) =>
  link.to ? (
    <Link to={link.to} className={className}>{link.label}</Link>
  ) : (
    <a href={link.href} target="_blank" rel="noreferrer" className={className} onClick={onOpen}>
      {link.label}
    </a>
  );

CardLink.propTypes = {
  link: PropTypes.shape({
    label: PropTypes.string.isRequired, to: PropTypes.string, href: PropTypes.string,
  }).isRequired,
  className: PropTypes.string,
  onOpen: PropTypes.func,
};

/** The two answers to "shall I?", with what went wrong if the house did not listen. */
export const Offer = ({ item, sending, failed, onAccept, onDecline, lead = false }) => (
  <>
    <button
      type="button"
      className={lead ? 'home-btn home-btn--lead' : 'home-btn home-btn--yes'}
      disabled={sending}
      onClick={() => onAccept(item.card)}
    >
      {item.card.data.accept_label}
    </button>
    <button type="button" className="home-btn" disabled={sending} onClick={() => onDecline(item.card)}>
      Leave it
    </button>
    {failed && <span role="alert" className="home-alert">That did not work. Try again.</span>}
  </>
);

Offer.propTypes = {
  item: PropTypes.object.isRequired,
  sending: PropTypes.bool,
  failed: PropTypes.bool,
  onAccept: PropTypes.func.isRequired,
  onDecline: PropTypes.func.isRequired,
  lead: PropTypes.bool,
};

/** What a person can say about any other card. "Not useful" asks why, because that is what teaches. */
export const Feedback = ({ item, onFeedback }) => {
  const [asking, setAsking] = useState(false);
  if (asking) {
    return (
      <div role="group" aria-label="Why was this not useful?" className="home-feedback">
        <span className="home-feedback__ask">Why?</span>
        {NOT_USEFUL_REASONS.map(({ value, label }) => (
          <button key={value} type="button" className="home-btn" onClick={() => onFeedback(item.card, 'not_useful', value)}>
            {label}
          </button>
        ))}
      </div>
    );
  }
  return (
    <div role="group" aria-label={`About: ${item.title}`} className="home-feedback">
      <button type="button" className="home-btn" onClick={() => onFeedback(item.card, 'acked')}>Got it</button>
      <button type="button" className="home-btn" onClick={() => onFeedback(item.card, 'dismissed')}>Hide it</button>
      <button type="button" className="home-btn" onClick={() => setAsking(true)}>Not useful</button>
    </div>
  );
};

Feedback.propTypes = {
  item: PropTypes.object.isRequired,
  onFeedback: PropTypes.func.isRequired,
};
