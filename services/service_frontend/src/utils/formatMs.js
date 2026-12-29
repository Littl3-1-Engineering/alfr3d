/** Milliseconds as minutes and seconds, 0:00. */
export const formatMs = (ms) => {
  if (!ms && ms !== 0) return '0:00';
  const total = Math.floor(ms / 1000);
  const m = Math.floor(total / 60);
  const s = total % 60;
  return `${m}:${s.toString().padStart(2, '0')}`;
};
