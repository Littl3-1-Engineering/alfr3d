import { useCallback, useEffect, useRef, useState } from 'react';
import { API_BASE_URL } from '../config';
import { apiFetch } from '../utils/apiClient';
import socket from '../utils/socket';

// Spotify takes a moment to report what it was just told, so ask twice.
const RESYNC_MS = [400, 2000];

/**
 * What Spotify is playing: the current state once, then every change the event stream announces.
 * `isOpen` stays true after a pause made here, so that whoever paused can also press play.
 */
export const useNowPlaying = () => {
  const [track, setTrack] = useState(null);
  const [isPlaying, setIsPlaying] = useState(false);
  const [progress, setProgress] = useState(0);
  const [device, setDevice] = useState(null);
  const [pausedHere, setPausedHere] = useState(false);
  const [failed, setFailed] = useState(false);
  const changesRef = useRef(0); // how many changes were heard, so that an older answer is dropped
  const timersRef = useRef([]);

  const sync = useCallback(async () => {
    const heard = changesRef.current;
    try {
      const response = await apiFetch(`${API_BASE_URL}/api/music/spotify/status`);
      if (!response.ok) return;
      const state = await response.json();
      if (state?.error || heard !== changesRef.current) return;
      const playing = Boolean(state?.is_playing && state.item);
      setIsPlaying(playing);
      if (playing) {
        setTrack(state.item);
        setProgress(state.progress_ms || 0);
        setDevice(state.device || null);
        setPausedHere(false);
      }
    } catch {
      // The event stream still announces the next change.
    }
  }, []);

  useEffect(() => {
    sync();

    const unsubscribe = socket.on('events', (events) => {
      const music = [...(events || [])]
        .reverse()
        .find((event) => event?.type === 'audio' && 'track' in event);
      if (!music) return;
      changesRef.current += 1;
      const playing = Boolean(music.is_playing && music.track);
      setIsPlaying(playing);
      if (playing) {
        setTrack(music.track);
        setProgress(music.track.progress_ms || 0);
        setPausedHere(false);
      }
    });

    return () => {
      changesRef.current += 1;
      timersRef.current.forEach(clearTimeout);
      unsubscribe();
    };
  }, [sync]);

  useEffect(() => {
    if (!isPlaying) return undefined;
    const interval = setInterval(() => {
      setProgress((current) => current + 1000);
    }, 1000);
    return () => clearInterval(interval);
  }, [isPlaying, track?.id]);

  const control = useCallback(async (action, body = {}) => {
    setFailed(false);
    let done = false;
    try {
      const response = await apiFetch(`${API_BASE_URL}/api/music/spotify/${action}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      done = response.ok;
    } catch {
      // Said below.
    }
    setFailed(!done);
    if (done) {
      changesRef.current += 1;
      if (action === 'pause') {
        setIsPlaying(false);
        setPausedHere(true);
      }
      if (action === 'play') setIsPlaying(true);
      if (action === 'seek') setProgress(body.position_ms);
    }
    timersRef.current.forEach(clearTimeout);
    timersRef.current = RESYNC_MS.map((ms) => setTimeout(sync, ms));
  }, [sync]);

  const seek = useCallback(
    (positionMs) => control('seek', { position_ms: positionMs, device_id: device?.id }),
    [control, device?.id],
  );

  const playing = isPlaying && track !== null;
  return {
    track,
    isPlaying: playing,
    isOpen: playing || (pausedHere && track !== null),
    progress,
    deviceName: device?.name || '',
    failed,
    control,
    seek,
  };
};
