import { fireEvent, render, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import SystemMap from './SystemMap';
import { useHealthMap } from '../hooks/useHealthMap';

vi.mock('../hooks/useHealthMap', () => ({ useHealthMap: vi.fn() }));
vi.mock('./HudRing', () => ({ default: () => null }));

const GB = 1024 ** 3;
const container = (service, label, extra = {}) => ({
  name: `alfr3d-${service}-1`, service, label, tier: 'core', status: 'ok', health: 'healthy', cpu: 2, mem: 1,
  mem_bytes: GB / 4, uptime_seconds: 7200, restarts: 0, depends_on: [], image: 'sample', ...extra,
});

const map = (extra = {}) => ({
  generated_at: new Date().toISOString(),
  outside_checked_at: new Date().toISOString(),
  host: {
    hostname: 'sample-host', model: 'Sample PC', os: 'Sample OS', kernel: '6.0', uptime_seconds: 86400 * 3,
    cpu_percent: 12, cpu_cores: [10, 14], cpu_model: 'Sample CPU', cpu_iowait: 0, temperature: null, load: [0.1, 0.2, 0.3],
    memory: { total: 16 * GB, used: 8 * GB, available: 8 * GB, swap_total: 0, swap_used: 0 },
    disks: [{ label: 'Main disk', total: 500 * GB, used: 450 * GB, free: 50 * GB }], drives: [],
    disk_read: 0, disk_write: 0, disk_busy: 0, net_rx: null, net_tx: null,
    updates: { total: null, security: null, stale: false }, backup: null, certs: null, learners: null,
  },
  history: { samples: [] },
  alfr3d: { version: '1.0', latest: null, update_available: false },
  containers: [
    container('service-speak', 'Voice', { status: 'warn', health: 'unhealthy', depends_on: ['kafka'] }),
    container('kafka', 'Message bus'),
    container('service-user', 'People'),
  ],
  cloud: [
    { id: 'voice', name: 'Google voice', purpose: 'Speech', status: 'ok', latency_ms: 20, used_by: ['service-speak'], message: 'Connected' },
    { id: 'spotify', name: 'Spotify', purpose: 'Music', status: 'off', latency_ms: null, used_by: [], message: null },
  ],
  home: [{
    id: 'homeassistant', name: 'Home Assistant', route: 'On this network', status: 'ok', online: 1, used_by: ['service-user'],
    devices: [
      { id: 1, name: 'Sample lamp', kind: 'light', status: 'online', via: 'homeassistant' },
      { id: 2, name: 'Sample lock', kind: 'lock', status: 'offline', via: 'homeassistant' },
    ],
  }],
  findings: [{ id: 'v', node: 'container.alfr3d-service-speak-1', severity: 'critical', title: 'Voice is down', detail: 'Failing.' }],
  ...extra,
});

const show = (state) => {
  useHealthMap.mockReturnValue({ data: undefined, error: null, isPending: false, ...state });
  return render(<SystemMap />);
};
const node = (zone, name) => within(screen.getByRole('region', { name: zone })).getByRole('button', { name });

describe('SystemMap', () => {
  beforeEach(() => vi.clearAllMocks());

  it('puts services outside, containers inside the machine, and devices in the home', () => {
    show({ data: map() });
    expect(node('In the cloud', /Google voice/)).toBeInTheDocument();
    expect(node('This machine', /Message bus/)).toBeInTheDocument();
    expect(node('In your home', /Home Assistant.*1 of 2 responding/)).toBeInTheDocument();
    expect(screen.getByText('Not set up: Spotify')).toBeInTheDocument();
  });

  it('says a reading is missing rather than zero', () => {
    show({ data: map() });
    expect(screen.getAllByText('No reading')).toHaveLength(2);
  });

  it('opens a problem on the map, dims what is unrelated, and closes on Escape', () => {
    show({ data: map() });
    expect(screen.getByRole('status')).toHaveTextContent('One thing needs attention');
    fireEvent.click(screen.getByRole('button', { name: /Voice is down/ }));

    expect(node('This machine', /Voice/)).toHaveAttribute('aria-pressed', 'true');
    expect(node('This machine', /Message bus/)).not.toHaveClass('hm-dim');
    expect(node('This machine', /People/)).toHaveClass('hm-dim');
    expect(node('In the cloud', /Google voice/)).not.toHaveClass('hm-dim');
    expect(screen.getByText('Failing', { exact: true })).toBeInTheDocument();

    fireEvent.keyDown(window, { key: 'Escape' });
    expect(node('This machine', /People/)).not.toHaveClass('hm-dim');
  });

  it('draws the machine while outside checks are still running, or Docker is silent', () => {
    show({ data: map({ cloud: null, home: null, containers: null, findings: [] }) });
    expect(screen.getByText(/Checking cloud services/)).toBeInTheDocument();
    expect(screen.getByText(/Docker isn.t answering/)).toBeInTheDocument();
    expect(screen.getByText('sample-host')).toBeInTheDocument();
  });

  it('keeps the last readings on screen and says so when contact is lost', () => {
    show({ data: map(), error: new Error('down') });
    expect(screen.getByRole('alert')).toHaveTextContent('Lost contact with Alfr3d');
    expect(screen.getByText('sample-host')).toBeInTheDocument();
  });

  it('tells anyone but the owner why there is no map', () => {
    show({ error: Object.assign(new Error('no'), { status: 403 }) });
    expect(screen.getByText(/Only the owner/)).toBeInTheDocument();
  });
});
