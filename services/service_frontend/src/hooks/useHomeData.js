import { useEffect } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { API_BASE_URL } from '../config';
import { apiFetch } from '../utils/apiClient';
import socket from '../utils/socket';

const MINUTE = 60 * 1000;

const read = async (path) => {
  const response = await apiFetch(`${API_BASE_URL}${path}`);
  if (!response.ok) throw new Error(`${path} answered ${response.status}`);
  return response.json();
};

/**
 * Everything on the home page except the cards. Each part stands alone: one that fails is simply
 * missing. `userId` is part of every cache key because the calendar and favourites are personal.
 */
export const useHomeData = (userId, isAuthenticated) => {
  const queryClient = useQueryClient();
  const key = (name) => ['home', userId ?? 'anyone', name];
  const part = (name, path, refetchInterval) => ({
    queryKey: key(name), queryFn: () => read(path), refetchInterval, staleTime: MINUTE,
  });

  const users = useQuery(part('users', '/api/users', 5 * MINUTE));
  const devices = useQuery(part('devices', '/api/iot/devices', 5 * MINUTE));
  const environment = useQuery(part('environment', '/api/environment', 5 * MINUTE));
  const calendar = useQuery(part('calendar', '/api/calendar/events', 5 * MINUTE));
  const containers = useQuery(part('containers', '/api/containers', 5 * MINUTE));
  const favorites = useQuery({ ...part('favorites', '/api/iot/favorites'), enabled: isAuthenticated });

  useEffect(() => {
    const keep = (name) => (data) => queryClient.setQueryData(['home', userId ?? 'anyone', name], data);
    const stopUsers = socket.on('users', keep('users'));
    const stopDevices = socket.on('iot_devices', keep('devices'));
    return () => {
      stopUsers?.();
      stopDevices?.();
    };
  }, [queryClient, userId]);

  return {
    users: users.data,
    devices: devices.data,
    environment: environment.data,
    events: calendar.data?.events,
    containers: containers.data,
    favoriteIds: (favorites.data || []).map((device) => device.id),
    timezone: environment.data?.timezone ?? calendar.data?.timezone ?? null,
    // The house as a whole is out of reach, not just one part of it.
    unreachable: [users, devices, environment].every((query) => query.isError),
  };
};
