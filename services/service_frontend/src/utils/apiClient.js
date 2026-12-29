/**
 * Drop-in replacement for `fetch()` that injects the bearer access token and, on a 401,
 * transparently refreshes it once and retries. Every backend call in the app, reads included,
 * should use `apiFetch` in place of the global `fetch` -- same signature (full URL string + fetch options),
 * so the migration is a pure rename.
 */
import * as authStore from './authStore';
import { SCREEN_HEADER, isSharedScreen } from './sharedScreen';

export async function apiFetch(url, options = {}) {
  return doFetch(url, options, /* isRetry */ false);
}

async function doFetch(url, options, isRetry) {
  const token = authStore.getAccessToken();
  const headers = { ...options.headers };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }

  if (isSharedScreen()) headers[SCREEN_HEADER] = 'shared';

  const response = await fetch(url, { ...options, headers });

  if (response.status === 401 && !isRetry && authStore.getRefreshToken()) {
    const refreshed = await authStore.refresh();
    if (refreshed) {
      return doFetch(url, options, /* isRetry */ true);
    }
  }

  return response;
}
