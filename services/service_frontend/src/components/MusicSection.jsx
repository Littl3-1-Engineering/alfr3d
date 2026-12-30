import { useState } from 'react';
import PropTypes from 'prop-types';

const Section = ({ icon: Icon, title, children, defaultOpen = true, right }) => {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <div className="glass rounded-2xl overflow-hidden mb-6">
      <div className="w-full flex items-center justify-between px-5 py-4">
        <span className="flex items-center gap-3 text-text-primary font-medium">
          <Icon className="w-5 h-5 text-fui-accent" />
          {title}
        </span>
        <div className="flex items-center gap-2">
          {right}
          <button
            type="button"
            onClick={() => setOpen(!open)}
            aria-expanded={open}
            aria-label={`${open ? 'Hide' : 'Show'} ${title}`}
            className="p-1 text-fui-text/60 hover:text-fui-accent"
          >
            <ChevronIcon open={open} />
          </button>
        </div>
      </div>
      {open && <div className="px-5 pb-5">{children}</div>}
    </div>
  );
};

Section.propTypes = {
  icon: PropTypes.elementType.isRequired,
  title: PropTypes.string.isRequired,
  children: PropTypes.node,
  defaultOpen: PropTypes.bool,
  right: PropTypes.node,
};

const ChevronIcon = ({ open }) => (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className={`transition-transform ${open ? 'rotate-90' : ''}`}>
    <path d="m9 18 6-6-6-6" />
  </svg>
);

ChevronIcon.propTypes = {
  open: PropTypes.bool.isRequired,
};

export default Section;
