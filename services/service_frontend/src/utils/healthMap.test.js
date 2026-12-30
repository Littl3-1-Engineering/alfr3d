import { describe, expect, it } from 'vitest';
import {
  containerGroups, formatBytes, formatPercent, headline, isExpectedAway, meterTone, nodeSeverity,
  relatedNodes, upkeep,
} from './healthMap';

const finding = (node, severity) => ({ id: `${node}-${severity}`, node, severity, title: 't', detail: 'd' });

describe('formatting', () => {
  it('keeps a missing reading missing instead of showing zero', () => {
    expect(formatBytes(null)).toBeNull();
    expect(formatPercent(undefined)).toBeNull();
    expect(formatBytes(0)).toBe('0 B');
    expect(formatPercent(0)).toBe('0%');
  });

  it('shows a small but real load as under one percent', () => {
    expect(formatPercent(0.2)).toBe('<1%');
  });
});

describe('verdict', () => {
  it('does not count notes as problems', () => {
    expect(headline([finding('host.upkeep', 'info')])).toEqual({ tier: 'ok', text: 'Everything is running well' });
  });

  it('takes the worst tier and counts every problem', () => {
    const verdict = headline([finding('a', 'warn'), finding('b', 'critical'), finding('c', 'info')]);
    expect(verdict).toEqual({ tier: 'critical', text: '2 things need attention' });
  });

  it('gives a node its worst finding', () => {
    const findings = [finding('host.disk', 'critical'), finding('host.disk', 'warn'), finding('host.cpu', 'info')];
    expect(nodeSeverity(findings, 'host.disk')).toBe('critical');
    expect(nodeSeverity(findings, 'host.memory')).toBeNull();
    expect(meterTone({ findings }, 'host.cpu')).toBe('plain');
  });
});

describe('relatedNodes', () => {
  const map = {
    containers: [
      { name: 'a-speak-1', service: 'service-speak', depends_on: ['kafka'] },
      { name: 'a-kafka-1', service: 'kafka', depends_on: [] },
      { name: 'a-api-1', service: 'service-api', depends_on: ['kafka'] },
    ],
    cloud: [{ id: 'smartthings', used_by: ['service-api'] }, { id: 'voice', used_by: ['service-speak'] }],
    home: [{ id: 'smartthings', used_by: ['service-api'] }],
  };

  it('joins a container to what it relies on, what relies on it and what it talks to', () => {
    expect([...relatedNodes(map, 'container.a-speak-1')].sort()).toEqual(
      ['cloud.voice', 'container.a-kafka-1', 'container.a-speak-1'],
    );
    expect(relatedNodes(map, 'container.a-kafka-1')).toContain('container.a-api-1');
  });

  it('joins the SmartThings hub to its cloud half', () => {
    expect(relatedNodes(map, 'home.smartthings')).toContain('cloud.smartthings');
  });

  it('singles nothing out for a host vital or a node that has gone', () => {
    expect(relatedNodes(map, 'host.cpu')).toBeNull();
    expect(relatedNodes(map, 'container.gone')).toBeNull();
  });
});

it('groups containers in reading order and leaves out empty groups', () => {
  const groups = containerGroups([{ tier: 'data', label: 'B' }, { tier: 'data', label: 'A' }, { tier: 'entry', label: 'C' }]);
  expect(groups.map((g) => [g.id, g.containers.map((c) => c.label)])).toEqual([['entry', ['C']], ['data', ['A', 'B']]]);
});

it('expects a printer to sleep but not a camera', () => {
  expect(isExpectedAway({ status: 'offline', via: 'network', kind: 'network' })).toBe(true);
  expect(isExpectedAway({ status: 'offline', via: 'network', kind: 'camera' })).toBe(false);
});

describe('upkeep', () => {
  const alfr3d = { version: '1', latest: '1', update_available: false };
  const host = (updates) => ({ updates: { total: null, security: null, stale: false, ...updates }, backup: null, certs: null, learners: null });
  const system = (updates) => upkeep(host(updates), alfr3d).find((i) => i.id === 'system');

  it('never calls an unchecked machine up to date', () => {
    expect(system({})).toMatchObject({ status: 'unknown', value: 'Not checked yet' });
    expect(system({ total: 0, security: 0, stale: true })).toMatchObject({ status: 'unknown', value: 'Check has stopped' });
  });

  it('puts security updates ahead of a pending restart', () => {
    expect(system({ total: 4, security: 1, reboot_required: true }).status).toBe('warn');
    expect(system({ total: 0, security: 0, reboot_required: true }).value).toBe('Restart needed');
    expect(system({ total: 0, security: 0 }).value).toBe('Up to date');
  });
});
