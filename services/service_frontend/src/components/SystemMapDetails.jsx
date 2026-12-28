// What the health map shows beside it once something is selected.

import PropTypes from 'prop-types';
import { Meter, StatusMark, Trend } from './HealthMarks';
import {
  formatAgo, formatBytes, formatDuration, formatPercent, formatRate, isExpectedAway,
  memoryPercent, meterTone, upkeep,
} from '../utils/healthMap';

const Facts = ({ rows }) => (
  <dl className="hm-facts">
    {rows.filter(([, value]) => value !== null && value !== undefined && value !== '').map(([label, value]) => (
      <div key={label}><dt>{label}</dt><dd>{value}</dd></div>
    ))}
  </dl>
);

Facts.propTypes = { rows: PropTypes.array.isRequired };

const Chart = ({ map, title, field, format, max }) => {
  const samples = map.history.samples;
  return (
    <figure className="hm-chart">
      <figcaption>{title}</figcaption>
      <Trend
        values={samples.map((s) => s[field])}
        times={samples.map((s) => s.t)}
        max={max}
        height={64}
        format={format}
        label={`${title}, last half hour`}
      />
      <span className="hm-axis"><span>30 min ago</span><span>now</span></span>
    </figure>
  );
};

Chart.propTypes = {
  map: PropTypes.object.isRequired,
  title: PropTypes.string.isRequired,
  field: PropTypes.string.isRequired,
  format: PropTypes.func.isRequired,
  max: PropTypes.number,
};

const Links = ({ title, items, onSelect }) => items.length > 0 && (
  <div className="hm-links">
    <h5>{title}</h5>
    {items.map((item) => (
      <button key={item.id} type="button" onClick={() => onSelect(item.id)}>{item.label}</button>
    ))}
  </div>
);

Links.propTypes = {
  title: PropTypes.string.isRequired,
  items: PropTypes.array.isRequired,
  onSelect: PropTypes.func.isRequired,
};

const asLink = (c) => ({ id: `container.${c.name}`, label: c.label });

const HOST_VIEWS = {
  'host.cpu': {
    title: 'Processor',
    body: (map) => {
      const { host } = map;
      return (
        <>
          <Chart map={map} title="Busy" field="cpu" format={formatPercent} max={100} />
          {host.cpu_cores.some((c) => c !== null) && (
            <div className="hm-cores">
              <h5>Each core now</h5>
              {host.cpu_cores.map((value, i) => (
                // Cores have no identity beyond their position.
                <span key={i} title={`Core ${i + 1}: ${formatPercent(value)}`}><Meter percent={value} /></span>
              ))}
            </div>
          )}
          {host.temperature !== null && (
            <Chart map={map} title="Temperature" field="temperature" format={(v) => `${v} °C`} max={105} />
          )}
          <Facts
            rows={[
              ['Model', host.cpu_model],
              ['Temperature', host.temperature === null ? 'This machine doesn’t report one' : `${host.temperature} °C`],
              ['Waiting on disk', formatPercent(host.cpu_iowait)],
              ['Load, 1, 5 and 15 min', host.load?.map((v) => v.toFixed(2)).join(', ')],
              ['On for', formatDuration(host.uptime_seconds)],
            ]}
          />
        </>
      );
    },
  },
  'host.memory': {
    title: 'Memory',
    body: (map) => {
      const { memory } = map.host;
      const biggest = [...(map.containers || [])].filter((c) => c.mem_bytes)
        .sort((a, b) => b.mem_bytes - a.mem_bytes).slice(0, 5);
      return (
        <>
          <Chart map={map} title="In use" field="memory" format={formatPercent} max={100} />
          {memory && (
            <Facts
              rows={[
                ['In use', `${formatBytes(memory.used)} (${formatPercent(memoryPercent(memory))})`],
                ['Available', formatBytes(memory.available)],
                ['Swap in use', memory.swap_total ? `${formatBytes(memory.swap_used)} of ${formatBytes(memory.swap_total)}` : 'No swap'],
              ]}
            />
          )}
          {biggest.length > 0 && <h5>Largest services</h5>}
          <Facts rows={biggest.map((c) => [c.label, formatBytes(c.mem_bytes)])} />
        </>
      );
    },
  },
  'host.disk': {
    title: 'Storage',
    body: (map) => (
      <>
        {map.host.disks.map((d, i) => (
          <div key={d.label} className="hm-disk">
            <h5>{d.label}</h5>
            <Meter percent={(100 * d.used) / d.total} tone={i === 0 ? meterTone(map, 'host.disk') : 'plain'} />
            <Facts rows={[['Free', formatBytes(d.free)], ['Used', formatBytes(d.used)], ['Size', formatBytes(d.total)]]} />
          </div>
        ))}
        <h5>Drives in this machine</h5>
        <Facts rows={map.host.drives.map((d) => [d.model || d.device, formatBytes(d.size)])} />
      </>
    ),
  },
  'host.io': {
    title: 'Disk and network activity',
    body: (map) => (
      <>
        <Chart map={map} title="Disk read" field="read" format={formatRate} />
        <Chart map={map} title="Disk write" field="write" format={formatRate} />
        <Facts rows={[['Disk busy', formatPercent(map.host.disk_busy)]]} />
        {map.host.net_rx === null ? (
          <p className="hm-hint">
            Network traffic can&rsquo;t be read. It needs the /host/net_dev mount in docker-compose.yml.
          </p>
        ) : (
          <>
            <Chart map={map} title="Network in" field="rx" format={formatRate} />
            <Chart map={map} title="Network out" field="tx" format={formatRate} />
          </>
        )}
      </>
    ),
  },
  'host.upkeep': {
    title: 'Upkeep',
    body: (map) => {
      const { host, alfr3d } = map;
      return (
        <>
          <ul className="hm-list">
            {upkeep(host, alfr3d).map((item) => (
              <li key={item.id}><StatusMark status={item.status} /><span>{item.label}</span><span>{item.value}</span></li>
            ))}
          </ul>
          <Facts
            rows={[
              ['System', host.os],
              ['Running kernel', host.kernel],
              ['Newest installed kernel', host.updates.kernel_installed],
              ['Updates last checked', formatAgo(host.updates.checked_at)],
              ['Package lists refreshed', formatAgo(host.updates.lists_at)],
              ['Backups kept', host.backup?.count],
            ]}
          />
          {!host.updates.checked_at && (
            <p className="hm-hint">
              System updates and backups are read by setup/host_usage.sh. Add it to this machine&rsquo;s crontab to fill these in.
            </p>
          )}
        </>
      );
    },
  },
};

const STATE = {
  ok: 'Running', idle: 'Finished', starting: 'Starting', warn: 'Not running normally', down: 'Down',
};

const ContainerView = ({ map, container: c, onSelect }) => {
  const all = map.containers;
  const outside = [
    ...(map.cloud || []).map((n) => ({ ...n, node: `cloud.${n.id}` })),
    ...(map.home || []).map((n) => ({ ...n, node: `home.${n.id}` })),
  ].filter((n) => n.status !== 'off' && n.used_by.includes(c.service));
  return (
    <>
      <Facts
        rows={[
          ['State', STATE[c.status]],
          ['Health check', { healthy: 'Passing', unhealthy: 'Failing', starting: 'Starting' }[c.health] || 'None defined'],
          ['Running for', formatDuration(c.uptime_seconds)],
          ['Restarts', c.restarts],
          ['Processor', c.status === 'idle' ? null : `${c.cpu}% of the machine`],
          ['Memory', formatBytes(c.mem_bytes)],
          ['Network in, total', formatBytes(c.net_rx_bytes)],
          ['Network out, total', formatBytes(c.net_tx_bytes)],
          ['Disk read, total', formatBytes(c.disk_read_bytes)],
          ['Disk written, total', formatBytes(c.disk_write_bytes)],
          ['Container', c.name],
          ['Image', c.image],
        ]}
      />
      <Links title="Relies on" onSelect={onSelect} items={all.filter((o) => (c.depends_on || []).includes(o.service)).map(asLink)} />
      <Links title="Relied on by" onSelect={onSelect} items={all.filter((o) => (o.depends_on || []).includes(c.service)).map(asLink)} />
      <Links title="Talks to" onSelect={onSelect} items={outside.map((n) => ({ id: n.node, label: n.name }))} />
    </>
  );
};

ContainerView.propTypes = {
  map: PropTypes.object.isRequired,
  container: PropTypes.object.isRequired,
  onSelect: PropTypes.func.isRequired,
};

const DEVICE_MARK = { online: 'ok', offline: 'warn', unknown: 'unknown' };

const DeviceList = ({ devices }) => {
  const rooms = new Map();
  devices.forEach((d) => {
    const room = d.room || '';
    rooms.set(room, [...(rooms.get(room) || []), d]);
  });
  return [...rooms].map(([room, members]) => (
    <div key={room}>
      {rooms.size > 1 && <h5>{room || 'No room set'}</h5>}
      <ul className="hm-list">
        {members.map((d) => (
          <li key={d.id}>
            <StatusMark status={isExpectedAway(d) ? 'idle' : DEVICE_MARK[d.status]} />
            <span>{d.name}</span>
            <span>{d.status === 'offline' && d.last_seen ? `seen ${formatAgo(d.last_seen)}` : d.status}</span>
          </li>
        ))}
      </ul>
    </div>
  ));
};

const SystemMapDetails = ({ map, id, onSelect }) => {
  const findings = map.findings.filter((f) => f.node === id);
  const [zone, ...rest] = id.split('.');
  const key = rest.join('.');
  const users = (node) => (map.containers || []).filter((c) => node.used_by.includes(c.service)).map(asLink);

  let title = 'No longer here';
  let subtitle = null;
  let body = <p className="hm-hint">This was removed since you selected it.</p>;

  if (HOST_VIEWS[id]) {
    title = HOST_VIEWS[id].title;
    body = HOST_VIEWS[id].body(map);
  } else if (zone === 'container') {
    const container = map.containers?.find((c) => c.name === key);
    if (container) {
      title = container.label;
      body = <ContainerView map={map} container={container} onSelect={onSelect} />;
    }
  } else if (zone === 'cloud') {
    const node = map.cloud?.find((n) => n.id === key);
    if (node) {
      title = node.name;
      subtitle = node.purpose;
      body = (
        <>
          <Facts
            rows={[
              ['Access', node.status === 'error' ? null : node.message],
              ['Answers in', node.latency_ms === null ? 'No answer' : `${node.latency_ms} ms`],
              ['Last checked', formatAgo(map.outside_checked_at)],
            ]}
          />
          <Links title="Used by" items={users(node)} onSelect={onSelect} />
        </>
      );
    } else if (!key) {
      title = 'In the cloud';
      body = null;
    }
  } else if (zone === 'home') {
    const hub = map.home?.find((n) => n.id === key);
    if (hub) {
      title = hub.name;
      subtitle = hub.route;
      body = (
        <>
          <DeviceList devices={hub.devices} />
          <Links title="Used by" items={users(hub)} onSelect={onSelect} />
        </>
      );
    }
  } else if (id === 'containers') {
    title = 'Services';
    body = null;
  }

  return (
    <>
      <h3 className="hm-details-title">{title}</h3>
      {subtitle && <p className="hm-hint">{subtitle}</p>}
      {findings.map((f) => (
        <p key={f.id} className={`hm-callout hm-callout-${f.severity}`}>
          <StatusMark status={f.severity} size={14} />
          <span><b>{f.title}</b>{f.detail}</span>
        </p>
      ))}
      {body}
    </>
  );
};

SystemMapDetails.propTypes = {
  map: PropTypes.object.isRequired,
  id: PropTypes.string.isRequired,
  onSelect: PropTypes.func.isRequired,
};

export default SystemMapDetails;
