// Pure helpers behind the health map (components/SystemMap.jsx). The backend decides what is
// wrong (service_api/routes/system_health.py); nothing here re-judges a reading.

const UNITS = ['B', 'KB', 'MB', 'GB', 'TB'];

export const formatBytes = (bytes) => {
  if (bytes === null || bytes === undefined) return null;
  let value = bytes;
  let unit = 0;
  while (value >= 1000 && unit < UNITS.length - 1) {
    value /= 1024;
    unit += 1;
  }
  const digits = unit === 0 || value >= 10 ? 0 : 1;
  return `${value.toFixed(digits)} ${UNITS[unit]}`;
};

export const formatRate = (bytes) => {
  const text = formatBytes(bytes);
  return text === null ? null : `${text}/s`;
};

export const formatPercent = (value) => {
  if (value === null || value === undefined) return null;
  return value > 0 && value < 1 ? '<1%' : `${Math.round(value)}%`;
};

export const formatDuration = (seconds) => {
  if (seconds === null || seconds === undefined) return null;
  const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;
  if (seconds < 90) return 'about a minute';
  if (seconds < 5400) return plural(Math.round(seconds / 60), 'minute');
  if (seconds < 172800) return plural(Math.round(seconds / 3600), 'hour');
  return plural(Math.round(seconds / 86400), 'day');
};

export const formatAgo = (iso, now = Date.now()) => {
  if (!iso) return null;
  const duration = formatDuration(Math.max(0, (now - Date.parse(iso)) / 1000));
  return `${duration} ago`;
};

/** One sentence for the whole system. Notes ("info") never change the verdict. */
export const headline = (findings = []) => {
  const critical = findings.filter((f) => f.severity === 'critical').length;
  const warn = findings.filter((f) => f.severity === 'warn').length;
  const total = critical + warn;
  if (total === 0) return { tier: 'ok', text: 'Everything is running well' };
  return {
    tier: critical ? 'critical' : 'warn',
    text: total === 1 ? 'One thing needs attention' : `${total} things need attention`,
  };
};

/** The worst severity reported against a node, or null. A finding on `cloud` covers the zone. */
export const nodeSeverity = (findings, node) => {
  const order = { info: 0, warn: 1, critical: 2 };
  return findings
    .filter((f) => f.node === node)
    .reduce((worst, f) => (worst === null || order[f.severity] > order[worst] ? f.severity : worst), null);
};

/** The Meter tone for a node: plain unless something is wrong with it. */
export const meterTone = (map, node) => {
  const severity = nodeSeverity(map.findings, node);
  return severity === 'warn' || severity === 'critical' ? severity : 'plain';
};

const containerId = (c) => `container.${c.name}`;

/** Every node id connected to `selected`, itself included, or null when it has no wiring (a host
 * vital affects everything, so nothing is singled out). */
export const relatedNodes = (map, selected) => {
  if (!map || !selected) return null;
  const containers = map.containers || [];
  const cloud = map.cloud || [];
  const home = map.home || [];
  const users = (services) => containers.filter((c) => services.includes(c.service)).map(containerId);

  if (selected.startsWith('container.')) {
    const self = containers.find((c) => containerId(c) === selected);
    if (!self) return null;
    return new Set([
      selected,
      ...users(self.depends_on || []),
      ...containers.filter((c) => (c.depends_on || []).includes(self.service)).map(containerId),
      ...cloud.filter((n) => n.used_by.includes(self.service)).map((n) => `cloud.${n.id}`),
      ...home.filter((n) => n.used_by.includes(self.service)).map((n) => `home.${n.id}`),
    ]);
  }
  const [zone, id] = selected.split('.');
  const node = (zone === 'cloud' ? cloud : zone === 'home' ? home : []).find((n) => n.id === id);
  if (!node) return null;
  const related = new Set([selected, ...users(node.used_by)]);
  if (id === 'smartthings') {
    related.add('cloud.smartthings');
    related.add('home.smartthings');
  }
  return related;
};

const TIERS = [
  ['entry', 'Way in'],
  ['mind', 'Intelligence'],
  ['core', 'Everyday work'],
  ['data', 'Storage and messages'],
  ['job', 'One-off jobs'],
  ['other', 'Other'],
];

/** [{ id, label, containers }] in reading order, without empty groups. */
export const containerGroups = (containers = []) =>
  TIERS.map(([id, label]) => ({
    id,
    label,
    containers: containers
      .filter((c) => c.tier === id)
      .sort((a, b) => a.label.localeCompare(b.label)),
  })).filter((group) => group.containers.length > 0);

export const memoryPercent = (memory) =>
  memory?.total ? (100 * memory.used) / memory.total : null;

/** Printers, TVs and consoles found by the network scan sleep and wake all day, so one being away
 * is not marked as trouble. A camera going quiet is. */
export const isExpectedAway = (device) =>
  device.status === 'offline' && device.via === 'network' && device.kind !== 'camera';

/** The backup and update facts, each { id, label, status, value }; status "unknown" when nobody
 * has been able to look, which is not the same as fine. */
export const upkeep = (host, alfr3d, now = Date.now()) => {
  const { updates, backup, certs, learners } = host;
  const looked = updates.total !== null && !updates.stale;
  const cert = certs?.certs?.filter((c) => c.days_left !== undefined)
    .sort((a, b) => a.days_left - b.days_left)[0];

  let system = { status: 'unknown', value: updates.stale ? 'Check has stopped' : 'Not checked yet' };
  if (looked && updates.security > 0) {
    system = { status: 'warn', value: `${updates.security} security, ${updates.total} in all` };
  } else if (looked && updates.reboot_required) {
    system = { status: 'info', value: 'Restart needed' };
  } else if (looked) {
    system = { status: 'ok', value: updates.total ? `${updates.total} waiting` : 'Up to date' };
  }

  const backupAge = backup ? (now - Date.parse(backup.newest_at)) / 3600000 : null;
  return [
    { id: 'system', label: 'System updates', ...system },
    {
      id: 'alfr3d',
      label: 'Alfr3d',
      status: alfr3d.update_available ? 'info' : alfr3d.latest ? 'ok' : 'unknown',
      value: alfr3d.update_available ? `${alfr3d.latest} available` : `Version ${alfr3d.version}`,
    },
    {
      id: 'backup',
      label: 'Database backup',
      status: backup ? (backupAge >= 96 ? 'critical' : backupAge >= 36 ? 'warn' : 'ok') : 'unknown',
      value: backup ? formatAgo(backup.newest_at, now) : 'None seen yet',
    },
    {
      id: 'cert',
      label: 'Certificate',
      status: { ok: 'ok', expiring: 'warn', expired: 'critical' }[certs?.status] || 'unknown',
      value: cert
        ? cert.days_left < 0 ? 'Expired' : `${Math.floor(cert.days_left)} days left`
        : 'Not readable',
    },
    {
      id: 'learners',
      label: 'Learning',
      status: learners?.stale?.length ? 'warn' : learners?.learners ? 'ok' : 'unknown',
      value: learners?.stale?.length
        ? `${learners.stale.length} behind`
        : learners?.learners ? 'Up to date' : 'Nothing learned yet',
    },
  ];
};
