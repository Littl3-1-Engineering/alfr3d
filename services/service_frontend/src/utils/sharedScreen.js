/**
 * "This is a shared screen": a per-browser setting for a tablet on the kitchen wall. The backend
 * (service_api/auth/read_gate.py) then sends it the house's cards only and refuses answers from it,
 * whoever is signed in. Changing it takes a page reload, so that the open
 * socket is replaced too.
 */
const KEY = 'alfr3d.sharedScreen';

export const SCREEN_HEADER = 'X-Alfr3d-Screen';

export const isSharedScreen = () => {
  try {
    return localStorage.getItem(KEY) === 'true';
  } catch {
    return false;
  }
};

export const setSharedScreen = (shared) => {
  if (shared) localStorage.setItem(KEY, 'true');
  else localStorage.removeItem(KEY);
};
