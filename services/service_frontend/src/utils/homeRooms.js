// The house panel on the home page: one line per room, or per device while devices have no room.
import { statusTier } from './containerStatus';
import { capitalize, degrees } from './homeCards';

const SWITCHABLE = ['light', 'switch', 'fan'];
const SHOWN = [...SWITCHABLE, 'lock', 'cover', 'climate', 'thermostat', 'media_player'];

const LOCK_STATES = { 1: 'locked', 2: 'unlocked', 3: 'jammed', 4: 'locking', 5: 'unlocking' };

// ESPHome's own state object, kept as it came for everything but sensors (common/esphome_utils.py).
// Home Assistant and SmartThings store a word there instead.
const espState = (device) => {
  const state = device.last_state?.state;
  return state !== null && typeof state === 'object' ? state : null;
};

/** The device's state as a word ("on", "locked"), or undefined when there is none to be had. */
const stateOf = (device) => {
  const esp = espState(device);
  if (esp && device.device_type === 'cover' && typeof esp.position === 'number') return esp.position > 0 ? 'open' : 'closed';
  if (esp && device.device_type === 'climate') return esp.mode === 0 ? 'off' : undefined;
  const value = esp ? esp.state : device.last_state?.state;
  if (typeof value === 'boolean') return value ? 'on' : 'off';
  if (esp && device.device_type === 'lock') return LOCK_STATES[value];
  return ['string', 'number'].includes(typeof value) ? String(value) : undefined;
};

const attributesOf = (device) => {
  const esp = espState(device);
  return esp
    ? { current_temperature: esp.current_temperature, temperature: esp.target_temperature }
    : device.last_state?.attributes || {};
};

export const isOn = (device) => device.online && stateOf(device) === 'on';

const readTemperature = (device) => {
  if (!device.online) return '';
  if (['climate', 'thermostat'].includes(device.device_type)) return degrees(attributesOf(device).current_temperature);
  const unit = attributesOf(device).unit_of_measurement;
  return device.device_type === 'sensor' && ['°C', '°F'].includes(unit) ? degrees(stateOf(device)) : '';
};

const describeDevice = (device) => {
  if (!device.online) return 'Not reachable';
  const state = stateOf(device);
  switch (device.device_type) {
    case 'climate':
    case 'thermostat': {
      const now = readTemperature(device);
      const target = degrees(attributesOf(device).temperature);
      if (state === 'off' || !target) return now ? `${now}, off` : 'Off';
      return now ? `${now}, set to ${target}` : `Set to ${target}`;
    }
    case 'media_player':
      return { playing: 'Playing', paused: 'Paused', off: 'Off' }[state] || 'Idle';
    default:
      return state && !['unknown', 'unavailable'].includes(state) ? capitalize(state) : 'Unknown';
  }
};

const describeRoom = (devices) => {
  const reachable = devices.filter((device) => device.online);
  const lights = reachable.filter((device) => device.device_type === 'light');
  const on = lights.filter(isOn).length;
  const playing = reachable.some((device) => device.device_type === 'media_player' && stateOf(device) === 'playing');
  const lock = reachable.find((device) => device.device_type === 'lock');
  const parts = [
    lock && stateOf(lock),
    lights.length > 0 && (on === 0 ? 'lights off' : `${on} light${on === 1 ? '' : 's'} on`),
    playing && 'something playing',
    reachable.map(readTemperature).find(Boolean),
  ].filter(Boolean);
  return capitalize(parts.join(', '));
};

/**
 * Lines for the panel: { key, name, text, targets, on }. `targets` are the ids the line's switch
 * turns on or off; empty when the line has no switch.
 */
export const houseLines = (devices, favoriteIds = [], limit = 7) => {
  const all = devices || [];
  const rooms = new Map();
  all.filter((device) => device.room).forEach((device) => {
    rooms.set(device.room, [...(rooms.get(device.room) || []), device]);
  });

  const roomLines = [...rooms.entries()]
    .map(([name, members]) => {
      const lights = members.filter((device) => device.online && device.device_type === 'light');
      return {
        key: `room:${name}`,
        name,
        text: describeRoom(members),
        targets: lights.map((device) => device.id),
        on: lights.some(isOn),
        switchLabel: `${name} lights`,
      };
    })
    .filter((line) => line.text)
    .sort((a, b) => a.name.localeCompare(b.name));

  const weight = (device) => (favoriteIds.includes(device.id) ? 0 : isOn(device) ? 1 : device.online ? 2 : 3);
  const deviceLines = all
    .filter((device) => !device.room && SHOWN.includes(device.device_type))
    .sort((a, b) => weight(a) - weight(b) || a.name.localeCompare(b.name))
    .map((device) => ({
      key: `device:${device.id}`,
      name: device.name,
      text: describeDevice(device),
      targets: device.online && SWITCHABLE.includes(device.device_type) ? [device.id] : [],
      on: isOn(device),
      switchLabel: device.name,
    }));

  const lines = [...roomLines, ...deviceLines];
  return { lines: lines.slice(0, limit), hidden: Math.max(0, lines.length - limit) };
};

/** How the machine itself is doing, or nothing when nobody could say. */
export const systemSentence = (containers) => {
  if (!containers?.length) return '';
  const bad = containers.filter((container) => statusTier(container) === 'bad').length;
  if (bad === 0) return 'Alfr3d is running well.';
  return bad === 1 ? 'One part of Alfr3d needs a look.' : `${bad} parts of Alfr3d need a look.`;
};
