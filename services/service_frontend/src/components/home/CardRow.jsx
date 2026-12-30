import { useId, useState } from 'react';
import PropTypes from 'prop-types';
import { replyTo } from '../../utils/homeCards';
import { CardLink, Feedback, Offer } from './CardActions';

/** One line under the sentence. Everything it can do is on the line or one tap away. */
const CardRow = ({ item, answer = null, acceptState = undefined, actions }) => {
  const [open, setOpen] = useState(false);
  const panelId = useId();

  if (answer) {
    return (
      <li className="home-row home-row--answered">
        <span role="status" className="home-row__text">{replyTo(answer)}</span>
        <Undo answer={answer} onUndo={actions.undo} />
      </li>
    );
  }

  const link = item.link && (
    <CardLink
      link={item.link}
      className="home-btn"
      onOpen={() => actions.reportTap(item.card, item.link.tapDetail || item.link.label.toLowerCase())}
    />
  );
  const canTalkBack = item.answerable && !item.canAccept && !item.card.urgent;
  return (
    <li className="home-row">
      <span className="home-row__text">
        {item.title}
        {item.detail && <span className="home-row__detail">{item.detail}</span>}
      </span>
      <span className="home-row__actions">
        {item.canAccept && (
          <Offer
            item={item}
            sending={acceptState === 'sending'}
            failed={acceptState === 'failed'}
            onAccept={actions.accept}
            onDecline={actions.decline}
          />
        )}
        {!item.link?.quiet && link}
        {canTalkBack && (
          <button
            type="button"
            className="home-btn home-btn--quiet"
            aria-expanded={open}
            aria-controls={panelId}
            aria-label={`Options for: ${item.title}`}
            onClick={() => setOpen((was) => !was)}
          >
            Options
          </button>
        )}
      </span>
      {canTalkBack && open && (
        <div id={panelId} className="home-row__more">
          {item.link?.quiet && link}
          <Feedback item={item} onFeedback={actions.feedback} />
        </div>
      )}
    </li>
  );
};

export const Undo = ({ answer, onUndo }) => (
  <>
    {answer.canUndo && (
      // The button that was pressed is gone, so the keyboard lands on what replaced it.
      <button
        type="button"
        autoFocus
        className="home-btn"
        disabled={answer.state === 'sending'}
        onClick={() => onUndo(answer.card)}
      >
        Undo
      </button>
    )}
    {answer.state === 'failed' && <span role="alert" className="home-alert">I could not undo that.</span>}
  </>
);

const answerShape = PropTypes.shape({
  card: PropTypes.object.isRequired,
  action: PropTypes.string.isRequired,
  canUndo: PropTypes.bool,
  state: PropTypes.string,
});

Undo.propTypes = { answer: answerShape.isRequired, onUndo: PropTypes.func.isRequired };

CardRow.propTypes = {
  item: PropTypes.object.isRequired,
  answer: answerShape,
  acceptState: PropTypes.string,
  actions: PropTypes.shape({
    accept: PropTypes.func, decline: PropTypes.func, undo: PropTypes.func,
    feedback: PropTypes.func, reportTap: PropTypes.func,
  }).isRequired,
};

export default CardRow;
