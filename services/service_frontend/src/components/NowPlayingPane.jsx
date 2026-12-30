import { useState } from 'react';
import { motion } from 'framer-motion';
import PropTypes from 'prop-types';
import { Disc3, Pause, Play, SkipBack, SkipForward } from 'lucide-react';
import { formatMs } from '../utils/formatMs';
import AudioVisualizer from './AudioVisualizer';

const SKIP = 'p-3 rounded-full border border-white/20 text-text-primary hover:text-fui-accent hover:border-fui-accent disabled:opacity-40';
const PLAY = 'p-4 rounded-full bg-primary/20 border border-primary text-primary hover:bg-primary/30 disabled:opacity-40';

const Control = ({ label, className, disabled, onClick, children }) => (
  <motion.button
    type="button"
    whileHover={{ scale: 1.1 }}
    whileTap={{ scale: 0.9 }}
    onClick={onClick}
    disabled={disabled}
    className={className}
    title={label}
    aria-label={label}
  >
    {children}
  </motion.button>
);

Control.propTypes = {
  label: PropTypes.string.isRequired,
  className: PropTypes.string.isRequired,
  disabled: PropTypes.bool,
  onClick: PropTypes.func.isRequired,
  children: PropTypes.node.isRequired,
};

/** What Spotify is playing: art, position, controls and waveform. On the Music page and on Home. */
const NowPlayingPane = ({
  item, isPlaying, progressMs, showControls = true, canControl = true, hasDevice = true, onControl, onSeek,
}) => {
  // Where the handle is while it is being dragged. Spotify hears only where it is let go.
  const [dragged, setDragged] = useState(null);
  const duration = item?.duration_ms || 0;
  const position = dragged ?? Math.min(progressMs, duration || progressMs);

  const letGo = () => {
    if (dragged === null) return;
    onSeek(dragged);
    setDragged(null);
  };

  return (
    <>
      <div className="flex flex-col sm:flex-row gap-6">
        <div className="now-playing__art w-48 h-48 shrink-0 rounded-lg overflow-hidden bg-white/5 flex items-center justify-center border border-white/10">
          {item?.album_art ? (
            <img src={item.album_art} alt={item.album || 'Album art'} className="w-full h-full object-cover" />
          ) : (
            <Disc3 className="w-16 h-16 text-fui-text/40" />
          )}
        </div>
        <div className="flex-1 min-w-0 flex flex-col justify-between">
          <div className="break-words">
            {item ? (
              <>
                <h3 className="now-playing__name text-xl font-semibold text-text-primary">{item.name}</h3>
                <p className="text-text-secondary">{item.artists?.join(', ')}</p>
                <p className="text-text-tertiary text-sm">{item.album}</p>
              </>
            ) : (
              <p className="text-text-tertiary">Nothing playing — pick a track or playlist below.</p>
            )}
          </div>

          <div className="space-y-2">
            {showControls ? (
              <input
                type="range"
                aria-label="Position in the track"
                aria-valuetext={`${formatMs(position)} of ${formatMs(duration)}`}
                min="0"
                max={duration}
                value={position}
                onChange={(e) => setDragged(Number(e.target.value))}
                onPointerUp={letGo}
                onKeyUp={letGo}
                onBlur={letGo}
                disabled={!item || !canControl}
                className="w-full accent-fui-accent disabled:opacity-40"
              />
            ) : (
              <div aria-hidden="true" className="h-1 mt-4 bg-fui-border/40">
                <div className="h-full bg-fui-accent" style={{ width: `${duration ? (position / duration) * 100 : 0}%` }} />
              </div>
            )}
            <div className="flex justify-between text-xs text-text-tertiary font-mono">
              <span>{formatMs(position)}</span>
              <span>{formatMs(duration)}</span>
            </div>
          </div>

          {showControls && (
            <div className="flex items-center justify-center gap-4 pt-2">
              <Control label="Previous" className={SKIP} disabled={!item || !canControl} onClick={() => onControl('previous')}>
                <SkipBack className="w-5 h-5" />
              </Control>
              <Control
                label={isPlaying ? 'Pause' : 'Play'}
                className={PLAY}
                disabled={!hasDevice || !canControl}
                onClick={() => onControl(isPlaying ? 'pause' : 'play')}
              >
                {isPlaying ? <Pause className="w-6 h-6" /> : <Play className="w-6 h-6" />}
              </Control>
              <Control label="Next" className={SKIP} disabled={!item || !canControl} onClick={() => onControl('next')}>
                <SkipForward className="w-5 h-5" />
              </Control>
            </div>
          )}
        </div>
      </div>

      <AudioVisualizer trackId={item?.id} isPlaying={isPlaying} progressMs={progressMs} />
    </>
  );
};

NowPlayingPane.propTypes = {
  item: PropTypes.object,
  isPlaying: PropTypes.bool,
  progressMs: PropTypes.number.isRequired,
  /** Off for guests and on shared screens, which only look. */
  showControls: PropTypes.bool,
  canControl: PropTypes.bool,
  hasDevice: PropTypes.bool,
  onControl: PropTypes.func.isRequired,
  onSeek: PropTypes.func.isRequired,
};

export default NowPlayingPane;
