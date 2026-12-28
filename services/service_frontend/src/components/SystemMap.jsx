// The health map: cloud services above, the machine and its containers in the middle, the
// devices in the home below. Position says where a thing physically is, and the lines between
// zones say how Alfr3d reaches it. Healthy things stay quiet so that a broken one stands out.

import PropTypes from 'prop-types';
import { useEffect, useMemo, useRef, useState } from 'react';
import {
  Blinds, Camera, Fan, Lightbulb, Lock, Radio, Router, Speaker, Thermometer, ToggleRight, X,
} from 'lucide-react';
import HudLoading from './HudLoading';
import HudRing from './HudRing';
import { Meter, StatusMark, Trend } from './HealthMarks';
import SystemMapDetails from './SystemMapDetails';
import { useHealthMap } from '../hooks/useHealthMap';
import {
  containerGroups, formatAgo, formatBytes, formatDuration, formatPercent, formatRate, headline, isExpectedAway,
  memoryPercent, meterTone, nodeSeverity, relatedNodes, upkeep,
} from '../utils/healthMap';
import './SystemMap.css';

const KIND_ICON = {
  light: Lightbulb, switch: ToggleRight, lock: Lock, climate: Thermometer, cover: Blinds, fan: Fan,
  media_player: Speaker, camera: Camera, sensor: Radio, binary_sensor: Radio, network: Router,
};

const CONTAINER_MARK = { ok: 'ok', idle: 'idle', starting: 'info', warn: 'warn', down: 'critical' };
// A problem reported against a node outranks its own state: an answering hub can hold a dead camera.
const markFor = (severity, own) => (severity && severity !== 'info' ? severity : own);
const OUTSIDE_MARK = { ok: 'ok', error: 'warn', unknown: 'unknown' };
const MAX_DEVICE_ICONS = 24;

const Node = ({ id, selected, related, onSelect, className = '', severity = null, label, children }) => (
  <button
    type="button"
    aria-pressed={selected === id}
    aria-label={label}
    onClick={() => onSelect(selected === id ? null : id)}
    className={[
      'hm-node', className,
      severity && severity !== 'info' ? `hm-node-${severity}` : '',
      related && !related.has(id) ? 'hm-dim' : '',
      related?.has(id) && selected !== id ? 'hm-related' : '',
    ].join(' ')}
  >
    {children}
  </button>
);

Node.propTypes = {
  id: PropTypes.string.isRequired,
  selected: PropTypes.string,
  related: PropTypes.instanceOf(Set),
  onSelect: PropTypes.func.isRequired,
  className: PropTypes.string,
  severity: PropTypes.string,
  label: PropTypes.string,
  children: PropTypes.node,
};

const Vital = ({ title, value, note, children }) => (
  <>
    <span className="hm-vital-title">{title}</span>
    <span className="hm-vital-value">{value ?? 'No reading'}</span>
    <span className="hm-vital-art">{children}</span>
    <span className="hm-vital-note">{note}</span>
  </>
);

Vital.propTypes = {
  title: PropTypes.string.isRequired,
  value: PropTypes.node,
  note: PropTypes.node,
  children: PropTypes.node,
};

const Pair = ({ rows, samples }) => {
  const top = Math.max(1024, ...samples.flatMap((s) => rows.map((r) => s[r.key] ?? 0)));
  return rows.map((r) => (
    <span className="hm-pair" key={r.key}>
      <span>{r.label}</span>
      <Trend values={samples.map((s) => s[r.key])} max={top} height={16} />
      <span>{formatRate(r.value) ?? 'No reading'}</span>
    </span>
  ));
};

const Host = ({ map, node }) => {
  const { host, history, findings, containers, alfr3d } = map;
  const samples = history.samples;
  const disk = host.disks[0];
  const severity = (id) => nodeSeverity(findings, id);

  return (
    <section className="hm-host" aria-label="This machine">
      <header className="hm-host-head">
        <h3>{host.hostname || 'This machine'}</h3>
        <p>
          {[host.model, host.os, `kernel ${host.kernel}`].filter(Boolean).join(', ')}
          {host.uptime_seconds !== null && `, on for ${formatDuration(host.uptime_seconds)}`}
        </p>
      </header>

      <div className="hm-vitals">
        <Node id="host.cpu" {...node} className="hm-vital" severity={severity('host.cpu')}>
          <Vital
            title="Processor"
            value={formatPercent(host.cpu_percent)}
            note={host.temperature === null ? `${host.cpu_cores.length} cores` : `${Math.round(host.temperature)} °C`}
          >
            <Trend values={samples.map((s) => s.cpu)} max={100} />
          </Vital>
        </Node>
        <Node id="host.memory" {...node} className="hm-vital" severity={severity('host.memory')}>
          <Vital
            title="Memory"
            value={formatPercent(memoryPercent(host.memory))}
            note={host.memory && `${formatBytes(host.memory.available)} available of ${formatBytes(host.memory.total)}`}
          >
            <Trend values={samples.map((s) => s.memory)} max={100} />
          </Vital>
        </Node>
        <Node id="host.disk" {...node} className="hm-vital" severity={severity('host.disk')}>
          <Vital
            title="Storage"
            value={disk ? `${formatBytes(disk.free)} free` : null}
            note={disk && `${formatPercent((100 * disk.used) / disk.total)} used of ${formatBytes(disk.total)}`}
          >
            <Meter percent={disk ? (100 * disk.used) / disk.total : 0} tone={meterTone(map, 'host.disk')} />
          </Vital>
        </Node>
        <Node id="host.io" {...node} className="hm-vital hm-vital-wide">
          <span className="hm-vital-title">Disk activity</span>
          <Pair
            samples={samples}
            rows={[
              { key: 'read', label: 'Read', value: host.disk_read },
              { key: 'write', label: 'Write', value: host.disk_write },
            ]}
          />
          <span className="hm-vital-title hm-vital-second">Network</span>
          <Pair
            samples={samples}
            rows={[
              { key: 'rx', label: 'In', value: host.net_rx },
              { key: 'tx', label: 'Out', value: host.net_tx },
            ]}
          />
        </Node>
        <Node id="host.upkeep" {...node} className="hm-vital hm-vital-wide" severity={severity('host.upkeep')}>
          <span className="hm-vital-title">Upkeep</span>
          <span className="hm-upkeep">
            {upkeep(host, alfr3d).map((item) => (
              <span key={item.id}>
                <StatusMark status={item.status} />
                <span>{item.label}</span>
                <span>{item.value}</span>
              </span>
            ))}
          </span>
        </Node>
      </div>

      <div className="hm-containers">
        {containers === null && (
          <p className="hm-empty">Docker isn&rsquo;t answering, so the services in here can&rsquo;t be shown.</p>
        )}
        {containerGroups(containers || []).map((group) => (
          <div key={group.id} className="hm-group" style={{ '--count': group.containers.length }}>
            <h4>{group.label}</h4>
            <div>
              {group.containers.map((c) => {
                const id = `container.${c.name}`;
                const memory = host.memory && c.mem_bytes ? (100 * c.mem_bytes) / host.memory.total : c.mem;
                return (
                  <Node key={c.name} id={id} {...node} className="hm-box" severity={severity(id)}>
                    <span className="hm-box-name">
                      <StatusMark status={markFor(severity(id), CONTAINER_MARK[c.status])} />
                      {c.label}
                    </span>
                    {c.status === 'idle' ? (
                      <span className="hm-box-idle">Finished, runs when needed</span>
                    ) : (
                      <>
                        <span className="hm-box-row"><span>CPU</span><Meter percent={c.cpu} /><span>{formatPercent(c.cpu)}</span></span>
                        <span className="hm-box-row"><span>RAM</span><Meter percent={memory} /><span>{formatBytes(c.mem_bytes) ?? formatPercent(c.mem)}</span></span>
                      </>
                    )}
                  </Node>
                );
              })}
            </div>
          </div>
        ))}
      </div>
    </section>
  );
};

Host.propTypes = { map: PropTypes.object.isRequired, node: PropTypes.object.isRequired };

const Cloud = ({ map, node }) => {
  const nodes = map.cloud;
  const on = (nodes || []).filter((n) => n.status !== 'off');
  const off = (nodes || []).filter((n) => n.status === 'off');
  return (
    <section className="hm-zone hm-cloud" aria-label="In the cloud">
      <header>
        <h3>In the cloud</h3>
        {off.length > 0 && <p>Not set up: {off.map((n) => n.name).join(', ')}</p>}
      </header>
      {nodes === null ? (
        <p className="hm-empty" role="status">Checking cloud services&hellip;</p>
      ) : (
        <div className="hm-row" style={{ '--count': on.length }}>
          {on.map((n) => (
            <div key={n.id} className={`hm-wired hm-wire-${n.status}`}>
              <Node id={`cloud.${n.id}`} {...node} className="hm-cloud-node" severity={nodeSeverity(map.findings, `cloud.${n.id}`)}>
                <span className="hm-box-name">{n.name}</span>
                <span className="hm-sub hm-cloud-state">
                  <StatusMark status={OUTSIDE_MARK[n.status]} />
                  {n.latency_ms === null ? 'No answer' : `${n.latency_ms} ms`}
                </span>
              </Node>
            </div>
          ))}
        </div>
      )}
    </section>
  );
};

Cloud.propTypes = Host.propTypes;

const TROUBLE_FIRST = { offline: 0, unknown: 1, online: 2 };

const Home = ({ map, node }) => (
  <section className="hm-zone hm-home" aria-label="In your home">
    {map.home === null ? (
      <p className="hm-empty" role="status">
        {map.cloud === null ? 'Checking the devices in your home…' : 'The device list couldn’t be read from the database.'}
      </p>
    ) : (
      <div className="hm-row" style={{ '--count': map.home.length }}>
        {map.home.map((hub) => {
          const id = `home.${hub.id}`;
          const devices = [...hub.devices].sort((a, b) => TROUBLE_FIRST[a.status] - TROUBLE_FIRST[b.status]);
          const severity = nodeSeverity(map.findings, id);
          return (
            <div key={hub.id} className={`hm-wired hm-wire-${hub.status} ${hub.id === 'smartthings' ? 'hm-wire-cloud' : ''}`}>
              <Node id={id} {...node} className="hm-hub" severity={severity}>
                <span className="hm-box-name"><StatusMark status={markFor(severity, OUTSIDE_MARK[hub.status])} />{hub.name}</span>
                <span className="hm-sub">
                  {hub.status === 'ok'
                    ? `${hub.online} of ${hub.devices.length} ${hub.id === 'network' ? 'seen now' : 'responding'}`
                    : `${hub.devices.length} devices, state unknown`}
                </span>
                <span className="hm-devices">
                  {devices.slice(0, MAX_DEVICE_ICONS).map((d) => {
                    const Icon = KIND_ICON[d.kind] || Radio;
                    return (
                      <span key={d.id} className={`hm-device hm-device-${isExpectedAway(d) ? 'away' : d.status}`} title={`${d.name}: ${d.status}`}>
                        <Icon size={15} strokeWidth={1.75} aria-hidden="true" />
                      </span>
                    );
                  })}
                  {devices.length > MAX_DEVICE_ICONS && <span className="hm-sub">+{devices.length - MAX_DEVICE_ICONS}</span>}
                </span>
              </Node>
            </div>
          );
        })}
      </div>
    )}
    <header>
      <h3>In your home</h3>
      {map.home?.length === 0 && <p>No devices yet. Connect Home Assistant, SmartThings or ESPHome under Integrations.</p>}
    </header>
  </section>
);

Home.propTypes = Host.propTypes;

const RING = {
  ok: { state: 'idle' },
  warn: { state: 'fault', tone: 'amber' },
  critical: { state: 'fault', tone: 'magenta' },
};

const Attention = ({ map, onSelect }) => {
  const verdict = headline(map.findings);
  return (
    <>
      <div className="hm-verdict">
        <HudRing shape="gear" size={38} {...RING[verdict.tier]} />
        <h3 role="status">{verdict.text}</h3>
      </div>
      {map.findings.length > 0 ? (
        <ul className="hm-findings">
          {map.findings.map((f) => (
            <li key={f.id}>
              <button type="button" onClick={() => onSelect(f.node)}>
                <StatusMark status={f.severity} size={14} />
                <span><b>{f.title}</b>{f.detail}</span>
              </button>
            </li>
          ))}
        </ul>
      ) : (
        <p className="hm-hint">Select anything on the map to see its details and what depends on it.</p>
      )}
    </>
  );
};

Attention.propTypes = { map: PropTypes.object.isRequired, onSelect: PropTypes.func.isRequired };

const SystemMap = () => {
  const { data: map, error, isPending } = useHealthMap();
  const [selected, setSelected] = useState(null);
  const related = useMemo(() => relatedNodes(map, selected), [map, selected]);
  const openedFrom = useRef(null);

  const select = (id) => {
    if (!selected) openedFrom.current = document.activeElement;
    setSelected(id);
  };

  // Hand focus back to where the details were opened from, which also scrolls it into view.
  const close = () => {
    setSelected(null);
    openedFrom.current?.focus?.();
  };

  useEffect(() => {
    if (!selected) return undefined;
    const onKey = (event) => { if (event.key === 'Escape') close(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [selected]);

  if (error?.status === 403) {
    return <p className="hm-empty">Only the owner can see the health of this machine.</p>;
  }
  if (isPending) return <HudLoading label="Reading the machine" size={32} className="h-64" />;
  if (!map) {
    return <p className="hm-empty" role="alert">The health map couldn&rsquo;t be loaded. Trying again every few seconds.</p>;
  }

  const node = { selected, related, onSelect: select };
  return (
    <div className="hm">
      <div className="hm-map">
        <Cloud map={map} node={node} />
        <Host map={map} node={node} />
        <Home map={map} node={node} />
      </div>
      <aside className={`hm-rail ${selected ? 'hm-rail-open' : ''}`} aria-label="Health details">
        <div className="hm-rail-body">
        {error && (
          <p className="hm-stale" role="alert">
            Lost contact with Alfr3d. These readings are from {formatAgo(map.generated_at)}.
          </p>
        )}
        {selected ? (
          <>
            <button type="button" className="hm-close" onClick={close}>
              <X size={16} aria-hidden="true" /> Close details
            </button>
            <SystemMapDetails map={map} id={selected} onSelect={select} />
          </>
        ) : (
          <Attention map={map} onSelect={select} />
        )}
        </div>
      </aside>
    </div>
  );
};

export default SystemMap;
