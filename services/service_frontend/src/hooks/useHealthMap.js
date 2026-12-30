import { useQuery } from '@tanstack/react-query';
import { API_BASE_URL } from '../config';
import { apiFetch } from '../utils/apiClient';

const POLL_MS = 5000;

/** The owner-only health map, polled while it is on screen. A 403 is final, so it isn't retried. */
export const useHealthMap = () =>
  useQuery({
    queryKey: ['health-map'],
    staleTime: 0,
    refetchInterval: (query) => (query.state.error?.status === 403 ? false : POLL_MS),
    retry: false,
    queryFn: async () => {
      const response = await apiFetch(`${API_BASE_URL}/api/system/health-map`);
      if (!response.ok) {
        const error = new Error('Failed to fetch the health map');
        error.status = response.status;
        throw error;
      }
      return response.json();
    },
  });
