import { useEffect, useState } from 'react';

/** The current time, moving on every `everyMs`. */
export const useNow = (everyMs = 15 * 1000) => {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const timer = setInterval(() => setNow(new Date()), everyMs);
    return () => clearInterval(timer);
  }, [everyMs]);
  return now;
};
