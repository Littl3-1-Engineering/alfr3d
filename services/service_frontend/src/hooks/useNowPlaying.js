import { useEffect, useRef, useState } from 'react';
import { API_BASE_URL } from '../config';
import { apiFetch } from '../utils/apiClient';
import socket from '../utils/socket';

/** What Spotify is playing: the current state once, then every change the event stream announces. */
export const useNowPlaying = () => {
  const [track, setTrack] = useState(null);
  const [isPlaying, setIsPlaying] = useState(false);
  const [progress, setProgress] = useState(0);
  const [deviceName, setDeviceName] = useState('');
  const eventReceivedRef = useRef(false);

  useEffect(() => {
    let cancelled = false;

    apiFetch(`${API_BASE_URL}/api/music/spotify/status`)
      .then((response) => (response.ok ? response.json() : Promise.reject(response.status)))
      .then((state) => {
        if (cancelled || state?.error || eventReceivedRef.current) return;
        if (state.is_playing && state.item) {
          setTrack(state.item);
          setIsPlaying(true);
          setProgress(state.progress_ms || 0);
          setDeviceName(state.device?.name || '');
        } else {
          setTrack(null);
          setIsPlaying(false);
        }
      })
      .catch(() => {});

    const unsubscribe = socket.on('events', (events) => {
      const music = [...(events || [])]
        .reverse()
        .find((event) => event?.type === 'audio' && 'track' in event);
      if (!music) return;
      eventReceivedRef.current = true;
      if (music.is_playing && music.track) {
        setTrack(music.track);
        setIsPlaying(true);
        setProgress(music.track.progress_ms || 0);
      } else {
        setTrack(null);
        setIsPlaying(false);
      }
    });

    return () => {
      cancelled = true;
      unsubscribe();
    };
  }, []);

  useEffect(() => {
    if (!isPlaying) return undefined;
    const interval = setInterval(() => {
      setProgress((current) => current + 1000);
    }, 1000);
    return () => clearInterval(interval);
  }, [isPlaying, track?.id]);

  return { track, isPlaying: isPlaying && track !== null, progress, deviceName };
};
