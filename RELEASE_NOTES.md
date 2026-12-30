# Release v0.6.0

## Release Name: House Rules

### Before you update:
- **Sign in on every screen and phone.** Reading anything now needs a signed-in user. A wall display
  that nobody signs in to stops showing data until someone does. `ALFR3D_OPEN_READS=true` in `.env`
  restores the old behaviour, only for a network you trust.
- **Change the old admin password.** Databases created by v0.5.0 or earlier contain a seeded admin
  account whose password hash is public. The API logs a `SECURITY` warning at startup until that
  password is changed.
- **Turn on personal cards.** An existing install keeps one shared card list until
  `ALFR3D_CARD_VIEWS=on` is added to `.env`. New installs have it from `.env.example`.
- **Internal ports are local.** MySQL, Redis, Kafka, Zookeeper and the routing engine listen on
  127.0.0.1 only. Anything on another machine that connects to them directly stops working unless
  `INFRA_BIND_ADDRESS` is set.
- **Deck.** Deck 1.2.6 and older still connect, but show house data only while signed in.
- Migrations 0062 to 0066 run as part of the update. 0062 drops the retired `entity_baselines`
  table.

### Notes:
- **Feature:** new home page. One sentence about what needs you, with its answer as a button, a dial
  of the day, and the house beside it. Answers can be undone for 10 seconds. It has its own layouts
  for phones, tablets, desktops and shared screens, and plays Spotify through the same player as
  Matrix. The menu is Home, Nexus, Domain and Matrix.
- **Feature:** cards per person, with the owner first. Mail, calendar and phone cards go only to the
  person they belong to, a dismissal hides a card only for whoever dismissed it, and guests and
  shared screens can read cards but not answer them. The owner's answer to a suggestion settles it
  for the house for 12 hours. Migration 0066.
- **Feature:** recommendation cards. When a learned habit is more than 80% likely, a card offers to
  do it. Accepting raises that habit's confidence and dismissing lowers it.
- **Feature:** system health map in Matrix, System, in place of the system monitor: the host, its
  containers, cloud services and the devices in the home, with what depends on what. Owner only.
  Pending OS updates and the backup age appear after the next `setup/host_usage.sh` cron run.
- **Feature:** `backup_health` card when the daily database backup goes stale; TLS certificate
  expiry in `/api/health`; `scripts/renew_tailscale_cert.sh` with a daily systemd timer.
- **Feature:** groundwork for acting on its own: a nightly discovery screen, a context ledger,
  autonomy policy tables and an owner-only Teach-me read API. No learned action runs without someone's tap.
  Migrations 0063 to 0065.
- **Security:** every read under `/api/` and the `/ws` socket needs a signed-in user; no account is
  seeded, so first-run owner setup works on a new install; camera stream URLs are encrypted at rest;
  `orjson` is replaced over unfixed advisories; the email card asks Gmail for headers only.
- **Fix:** Kafka waits for its old registration to expire instead of failing its first start after a
  hard stop, and `service-user` no longer rereads its whole topic on every restart.
- **Fix:** routines can switch Home Assistant lamps (`iot_on` and `iot_off` actions); presence is
  scored on whether it was right; the lamp predictor looks at the household's own changes and
  ignores what routines did.
- **Fix:** LAN device names are found through the gateway and mDNS; Kafka messages are decoded as
  UTF-8; map tiles moved from CARTO to Esri.
- **Chore:** the situational-awareness engine is split into modules; dependency updates.

# Release v0.5.0

## Release Name: Learning Curve

### Notes:
- **Feature:** every situational-awareness card now reads a learned model instead of a hand-set
  threshold: `climate_deviation`, `attention_focus`, `wind_down_signal`, `rhythm_break_anomaly`,
  `departure_anomaly` and `household_unusual_day` (which also learns its own features and sets its
  own bar from the household's past days). Each person gets their own presence bridge. The old
  device, household and room `entity_baselines` rows are retired. Stability (how much to trust a
  learner after a routine changes) is measured for the stay, daytime and device-rhythm learners,
  and device-rhythm stability is measured per day type, so a school break no longer holds down a
  weekend flag.
- **Feature:** `device_health` card. Household hardware (devices owned by the `alfr3d` system user:
  camera, sensor) that has been offline longer than max(2 h, 1.5x the longest offline stretch it
  ordinarily shows) gets its own card; those devices no longer get rhythm cards. Quiet while an
  integration is unreachable. Thresholds are untuned against a real outage.
- **Feature:** card feedback semantics (got it / swipe / not useful with a reason), card
  impressions (surface, id, visible time, what a tap opened) and a later "shown" no longer cancels
  a feedback cooldown. Migration 0061.
- **Feature:** Layer 2 gained a second independent witness (Deck network) for "someone is away
  unusually"; disk and lake growth monitoring with a `disk_health` card; daily gzipped DB backup
  with 7-day rotation; configurable quiet hours (default 22:00-07:00).
- **Feature:** local certificate authority and a self-healing HTTPS certificate (`service_tls`), so
  the Deck pairs once and survives a new IP address; per-user UI theme sync; the phone-speech SSE
  stream `GET /api/events/stream`; local speech playback on the USB speaker; the daily wisdom quote
  in katakana and Yuji Boku brush font.
- **Fix:** the device-rhythm loader counted every idle hour as online (#362), which made every
  device look always-on and every offline period a deviation. Fixed; the shadow review gained
  `--since` and counts the cards actually shown.
- **Fix:** one `play_start` per song, not two; HA entity renames and removed entities are tracked
  and pruned; HA state persists after a control command and `switch` is a device type; sensor
  readings show as whole numbers; `alfr3d.service` rebuilds images and times out instead of hanging.
- **Chore:** dependency updates across the API, device, speak and frontend services.

# Release v0.4.10

## Release Name: Button Up

### Notes:
- **Feature:** Cyber HUD buttons are now real device controls. Quick Controls and the Blueprint
  ControlBlade use a shared `DeviceToggleButton` (HudRing-based) for every literal on/off action --
  light/switch/fan/climate power, lock/unlock, and a TV's Power -- replacing the old pill toggles
  and text buttons. A TV (media_player) gains a dedicated Power toggle distinct from Play/Pause and
  a Volume slider in the compact tile. Also adds the clickable button gallery to Matrix's
  Customizations tab.
- **Feature:** `system_health` situational-awareness card. A debounced probe (every 5 minutes, two
  consecutive failures) of the configured Home Assistant / SmartThings integration fires an urgent,
  never-suppressible card, so an integration outage no longer reads silently as "every device is
  offline".
- **Fix:** `POST /api/context/card-interaction` now stamps `user_id` from the caller's JWT instead
  of trusting the request body (no client ever sent it, so every stored row had a NULL user).
- **Fix:** web sessions survive long-lived tabs. The refresh token moved to `localStorage` (with a
  `sessionStorage` migration); only a 401/403 from `/refresh` clears the session, transient errors
  retry with backoff; the access token refreshes proactively before expiry and on
  visibility/online events; cross-tab refreshes are serialized via a Web Lock; the refresh grace
  window grew from 10s to 60s.
- **Fix:** the Redis cache could never store the environment record, because MySQL `decimal`
  coordinates are Python `Decimal` and the serializer had no encoder; the failure was swallowed at
  WARNING. Coordinates are now cast to float at the source, the serializer has a `Decimal` handler,
  and a serialization failure logs at ERROR. Deployed and live-verified on the NUC.
- **Fix:** quips no longer get run through the "rephrase this announcement" prompt (the LLM was
  replying that the announcement was empty); off-task or over-long LLM replies are discarded in
  favour of the original text.
- **Fix:** the greeting's midday boundary is noon, not 11:00 ("Good afternoon" arrived an hour
  early).
- **Chore:** dependency updates -- aioesphomeapi, pyjwt, starlette, uvicorn, anthropic, sqlalchemy
  (2.1 floor for tests and migrations), `@tanstack/react-query`, lucide-react, vite, undici,
  jsdom 30, brace-expansion. `eslint` 10 deliberately not taken (needs a `react-hooks` 7 upgrade).
- **Ops:** this is the first release intended to be applied to the production NUC through the
  v0.4.9 self-service **Update Now** flow rather than by hand over SSH -- see
  `todo/todo_selfservice_release_update.md`.

pytest: 648 passed, 9 skipped (MySQL-integration-only). npm test: 187/187.

# Release v0.4.9

## Release Name: Room Service

### Notes:
- **Feature:** Self-service updates, phase 1 of 3 — detection and display. `GET
  /api/system/update-check` polls the GitHub releases API (cached 6h via the existing Redis-backed
  `_get_cached_or_fetch`, never blocking a page load if GitHub is unreachable — fails open to
  `update_available: false`) and compares against `services/VERSION`. A dismissible top-of-app
  banner and a version row in the System panel surface it to `owner`/`technoking` accounts;
  dismissal is keyed to the release tag in `sessionStorage` so a newer release isn't silently
  suppressed by an old dismiss.
- **Feature:** Self-service updates, phase 2 — execution. `POST /api/system/update/start` (same
  `owner`/`technoking`-only tier as `restart_service`/`database/backup`, plus re-entering the
  caller's own password — reusing `/api/auth/change-password`'s existing verification, not new
  infrastructure) takes a database backup, then spawns a one-shot, never-`up -d`'d
  `service-updater` container (`docker run -d --rm` via `service-api`'s existing docker.sock) that
  does the actual `git fetch`/checkout, `docker compose build`, `alembic` migration, and
  `docker compose up -d`, polling every container's health for up to 360s (derived from the
  slowest real healthcheck's worst-case-to-unhealthy timing, `service-daemon` at 300s, plus margin
  for all 13 containers restarting at once). A build or migration failure reverts the git checkout
  and leaves the running containers untouched — proven safe by construction, not just by
  intention. If containers come up unhealthy after a successful migration, the images are
  automatically re-tagged back to the previous version and redeployed once; the database is
  deliberately *never* auto-restored in that case, since the schema may already be ahead of the
  code being rolled back to — that decision is surfaced to a human instead of guessed at.
- **Feature:** Self-service updates, phase 3 — the actual button. An **Update Now** confirm modal
  shows the release notes body and requires the password re-entry above before submitting; a live
  progress banner subscribes to a new `"update_status"` WebSocket channel (service-api
  re-broadcasting the updater container's status file, since the ephemeral container has no
  FastAPI app of its own to broadcast from directly), falling back to polling
  `GET /api/system/update/status` if the socket drops.
- **Fix:** `backup_database()`'s output filename was a fixed `{db_name}.sql` — a routine manual
  backup could silently clobber the safety backup an in-progress update had just taken, since both
  wrote to the same path. Now timestamped (`{db_name}_{timestamp}.sql`); nothing reads the old
  fixed name.
- **Fix:** `/backups` was never a persistent Docker volume — just `service-api`'s own writable
  container layer, which the self-service-update flow itself deletes every time it recreates
  `service-api`. New `db_backups` named volume closes the gap.
- **Fix (found via a real dry run, not a hypothetical):** the ephemeral updater container's git
  operations failed with "dubious ownership" (the bind-mounted repo is owned by the host user, not
  the container's own UID) — fixed with `git config --global --add safe.directory '*'`.
- **Fix (found via the same dry run):** a second, worse instance of the docker-from-docker path
  problem `HOST_REPO_PATH` already existed to solve — `docker compose`, run from inside the
  ephemeral container but talking to the *host's* daemon, resolves docker-compose.yml's own
  relative bind mounts (`./nginx.conf`, `./certs`) against its own cwd and hands that resolved
  path straight to the host daemon. A cwd of `/repo` caused Docker to silently create an empty
  directory at `/repo` on the **real host filesystem** and then fail trying to bind-mount it over
  the file nginx expected. Fixed by mounting the repo at the same absolute path inside the
  container as on the host, everywhere, instead of a translated one.
- **Ops:** Verified via an isolated scratch dry run — a second local clone, a second Compose
  project (`alfr3dtest`), no shared ports or network with the real stack (`service-daemon` and
  `service-device`'s `network_mode: host` had to be reworked for the scratch copy specifically, or
  they'd have reached the *real* production Kafka/MySQL on `localhost`). Confirmed: a broken build
  reverts git and never touches running containers; a broken migration does the same and leaves
  `alembic_version` untouched; the container-rollback path re-tags images back to the *exact* prior
  image ID (confirmed by direct ID comparison, not just log text) and the stack always eventually
  settles back to fully healthy. The specific "does this settle within 360s" timing could not be
  cleanly confirmed in that environment — running two full 12-container stacks on one 15GB host
  produced genuine, measurable resource contention (free memory into the low hundreds of MB, swap
  usage climbing past 5GB, an unrelated container restarting on its own) that slowed real container
  boot sequencing regardless of this feature's own correctness. Worth a real check under normal
  single-stack load; the 360s figure itself is independently justified from real
  `docker-compose.yml` healthcheck timings, not just this test run.
- **Docs:** Found, documented, and deliberately *not* fixed here: `setup/createTables.sql`'s
  `DELIMITER` handling around the two `CREATE EVENT` statements is ordered wrong (the delimiter
  change meant to protect a statement's internal semicolon comes after that statement instead of
  before), which only surfaces when running the file from scratch against a truly empty database —
  this system's own schema predates the bug. Full writeup and the fix (verified working) in the
  scratch clone used for the dry run above; out of scope for this release.
- **Non-goals, both deliberate:** automatic database restore on rollback (a human decision, always
  — see the Feature note above) and Android (`alfr3d_deck`) self-update, which already goes
  through the Play Store.

Full design writeup, including the two architecture options not chosen and why, in
`todo/todo_selfservice_release_update.md`.

# Release v0.4.8

## Release Name: Vital Signs

### Notes:
- **Fix:** The Nexus container-health panel reported a perfectly healthy Kafka as **0% /
  CRITICAL**, roughly one poll in seven. `docker stats` reports `{{.CPUPerc}}` summed across
  cores, so on the 4-core NUC it ranges 0-400%; the API passed that straight through and the
  frontend's `100 - max(cpu, mem, disk)` went negative and clamped to zero. Kafka tripped it
  because its own healthcheck spawns a full JVM every 10s. CPU is now normalized by the host's
  core count (`docker info --format {{.NCPU}}`, cached), so the figure stays inside 0-100.
- **Fix:** Container health is no longer derived from resource usage at all. The old formula
  encoded "busy = dying", which is backwards for a broker — normalizing CPU alone would have
  stopped the 0% while still calling a genuinely busy container DEGRADED. `/api/containers` now
  reports Docker's own verdict (`state`, `health`, `restarts`) alongside `cpu`/`mem`, and the
  panel shows a *utilization* bar coloured by *status*. A container can be busy and green.
- **Fix:** `mysql`, `redis` and `zookeeper` were missing from the panel entirely — 10 containers
  shown instead of 13. They carried hash-prefixed names and the API filtered on
  `name.startswith("alfr3d")`. The filter is now a substring match, which is also the more
  robust choice given the naming trap below.
- **Fix:** The `disk` metric is gone. It read a hardcoded `15.0` for 9 of 10 containers (kB/B
  writable-layer sizes matched neither the `MB` nor `GB` branch), its `GB * 100` branch pinned
  anything over 1GB to 100% — a second silent route to 0% health — and nothing else consumed it.
  Per-container writable bytes are a housekeeping stat, not a health signal.
- **Feature:** Healthchecks for the eight containers that had none — `service-api`,
  `service-frontend`, `service-user`, `service-device`, `service-environment`, `service-daemon`,
  `routing` and `zookeeper`. **All 13 containers now report a real health verdict**, where
  before only 5 did and the rest could only say "the process has not exited."
- **Feature:** `common/heartbeat.py`, a shared liveness file for services whose main loop has no
  HTTP surface. A wedged Kafka consumer keeps its process alive, so PID liveness says nothing;
  each consumer touches a file as it makes progress and the HEALTHCHECK fails on staleness.
  `service_speak`'s hand-rolled version now delegates here. The daemon gets a 300s window rather
  than 90s, because one `MyDaemon.run()` cycle is a 60s sleep plus the routine and SA work.
- **Fix:** `service-api` has no curl or wget, so its healthcheck probes `/api/health` with the
  interpreter that is already in the image. `routing`'s previous "no healthcheck" note *guessed*
  the OSRM image lacked probe tools; measured this time — true for curl/wget/nc, but it ships
  `bash`, so `/dev/tcp` gives a real HTTP round trip. `zookeeper` uses `srvr` rather than the
  more obvious `ruok`, which this image does not allowlist.
- **Ops:** `mysql`, `redis` and `zookeeper` had been **un-recreatable by compose since
  2026-09-12** and nothing surfaced it for ten days. Compose recreates by renaming the old
  container to `<id-prefix>_<name>` as a backup; that sequence was interrupted (the
  docker-compose v1/v2 incident), so the name stuck and every later recreate tried to rename a
  container to its own current name and died on the conflict. Fixed with `docker rename` —
  metadata-only, no restart — and confirmed with a `--dry-run --force-recreate`. Full writeup
  and the remaining zookeeper anonymous-volume risk in
  `todo/todo_compose_container_name_collision.md`.
- **Docs:** New `todo/todo_redis_decimal_serialization.md` — `redis_set()` calls
  `orjson.dumps()` with no `default=`, so any payload carrying a `decimal.Decimal` (the
  `environment` table's `latitude`/`longitude`) fails to cache and the failure is swallowed at
  WARNING. Degraded rather than broken, because `TTLCache` also keeps an in-memory copy. Found
  here, deliberately not fixed here.
- **Verified:** Deployed to the production NUC and checked live — 13/13 containers healthy, 25
  consecutive Kafka samples with a maximum CPU of 33.1% and none over 100% (against 15-16% of
  samples over 100% before), all 9 Kafka topics and the ZK node count intact across the
  zookeeper recreate. Batching the collector's docker calls from `1 + 2N` down to 3 also cut
  `/api/containers` from ~20s to ~2.1s and the WebSocket broadcast interval from ~30s to ~12.7s.

# Release v0.4.7

## Release Name: Second Opinion

### Notes:
- **Feature:** Nexus panel navigation is now a preference. v0.4.6 replaced the six vertical-text
  edge tabs with the HUD launcher ring around the Core outright; "nobody wants the tabs" was an
  assumption rather than a finding, so the removal becomes a choice instead — Matrix >
  Customizations > **Nexus Navigation** picks **Orbit Rings** (the default, unchanged) or
  **Edge Tabs**. Both modes drive the same panels and the same open/close state; only the
  control changes, and the choice persists per browser.
- **Feature:** A `UiPrefs` provider beside the existing theme provider, for UI preferences that
  aren't colours (`alfr3d-nexus-nav` in `localStorage`). Unrecognised or unreadable values fall
  back to the default, so a blocked store degrades to the standard look rather than to nothing.
- **Accessibility:** The restored edge tab is labelled with the bare panel title plus
  `aria-expanded`, not "Close <title>" — that name belongs to the panel's own corner close
  control, and two buttons answering to it would have been ambiguous. The corner close control
  and `Escape`, both added when the tabs were removed, stay live in **both** modes.
- **Unchanged:** the ring shape vocabulary, the state machine, and the three discipline rules
  from v0.4.6. The ring is still what ALFR3D leads with.

# Release v0.4.6

## Release Name: Heads Up

### Notes:
- **Feature:** Animated cyber HUD rings — a new `HudRing`/`HudLoading` component family
  replaces every generic spinner, "Loading..." string, and plain circular border across the
  dashboard with a shared shape+state vocabulary. Compass Ring, Split-Arc Ring, and Gear Dial
  carry real system meaning (acquire/lock, handshake/sync, process/compute); five identity
  shapes distinguish launchers and menu items; idle/working/resolve/active/fault states, with
  every ring always in motion except `fault`.
- **Feature:** Boot sequence becomes a HUD checklist — each `NexusLoader` line carries a ring
  that spins while the step runs and bounce-settles as it completes.
- **Feature:** Event stream glyphs, Core's launcher ring, Quick Controls tiles, and the
  per-routine run button in Routines all adopt the same ring vocabulary. A real bug surfaced
  along the way: Routines' `handleRun` was silently treating any non-2xx response as success.
- **Accessibility:** `prefers-reduced-motion` hard-stops all rotation; colour and the
  corner-bracket "selection" frame still carry state.
- **Design credit:** Goran Spasojevic (@gorango) — "cyber btns" CodePen, recreated from scratch
  in React/Framer Motion, not ported.

Full detail and on-device/browser verification log in
`todo/todo_cyber_hud_buttons_frontend.md`.

# Release v0.4.5

## Release Name: Diminishing Returns

### Notes:
- **Feature:** Continuous-stay guest decay — a guest who's actually moved in for a while (weeks,
  not hours) no longer reads as a fresh drop-in. Tracks each guest's current unbroken stay
  (`user.continuous_stay_since`, reset on a real 24h+ departure gap) and decays their contribution
  to both the household "energy" score and their SA cards' priority the longer they stay —
  front-loaded, crossing zero around day 14, and allowed to go negative (bounded) past that. Once
  negative, a new `guest_overstay_advisory` card nudges promoting them to resident or addressing
  the stay. RBAC/permissions are untouched — `guest` stays strictly read-only.
- **Feature:** SA-9 Phase 1 — `climate_advisory`, a fixed-threshold indoor comfort advisory read
  from the household's first accepted ESPHome temperature/humidity sensor.
- **Feature:** SA-9 Phase 2 — `climate_deviation`, a baseline-learned sibling to `climate_advisory`
  that fires on genuine deviation from what's typical for the current time of day, backed by a new
  `smarthome_sensor_history` table (730d retention) and a `time_of_day_bucket` dimension on
  `entity_baselines`.
- **Security:** Removed the dead ntfy.sh event relay from `service_api` — a legacy Tasker
  integration path that was posting household SA event data to a public, unauthenticated ntfy.sh
  topic.
- **Docs:** Restored the SA-8 BLE presence sensing todo doc (wrongly deleted by a prior cleanup)
  and re-verified it's still dead — MAC randomization defeats it structurally, confirmed again
  against the real NUC.

# Release v0.4.4

## Release Name: First Light

### Notes:
- **Fix:** ESPHome node discovery (`POST /api/iot/esphome/discover`) ran its mDNS scan inside
  `service-api`, which is on the bridge network and can never see LAN multicast traffic — it would
  silently report "0 nodes found" on any real household LAN. Now dispatches to `service-device`
  (host network mode) via Kafka, matching the original design.
- **Feature:** Manual "add by IP" fallback for onboarding an ESPHome node when mDNS discovery
  can't reach it (Wi-Fi client isolation, a VLAN, an AP that blocks multicast) — connects directly
  by IP and feeds into the same accept pipeline discovery-based onboarding uses.
- **Fix:** ESPHome sensor/binary_sensor readings were stored one shape level deeper than the
  frontend expects, crashing `ControlBlade`'s sensor panel ("Objects are not valid as a React
  child") the moment a real sensor was opened. Normalized to the same shape Home Assistant
  entities already use.
- **Fix:** A blank `"Failed to accept node: "` alert when ESPHome onboarding hit a bare
  `asyncio.TimeoutError` (its string form is empty) — falls back to the exception's type name.
- **Fix:** `service_speak`'s mute-check rename (`check_mute` → `get_mute_state`) left CI red on 6
  stale test mocks; repaired.
- **Fix:** Sunrise/Sunset/Bedtime routine quips were almost never spoken because the sleeping-hours
  gate and the routine window shared the same boundary. Sleeping and empty-house are now
  independent signals, and an empty (but not sleeping) house still emits the speak event for the
  Deck app's phone-speech relay.
- **Verified:** ESPHome's base integration (discovery, accept, poll sync) confirmed end-to-end
  against real hardware (an Athom ESP32-C3 temp/humidity sensor) for the first time since it
  shipped. Phase 5's persistent push connection remains unconfirmed against this device, traced to
  its own poor Wi-Fi link (70%+ packet loss measured directly from the NUC), not a code issue.
- **Security:** Resolved a batch of Aikido findings — CI credential persistence, Kubernetes
  non-root/capability hardening, two static-scanner false positives, a certificate-validation
  dependency floor.
- **Chore:** Dependency updates across services (aioesphomeapi, alembic, pyjwt, starlette, docker,
  uvicorn, vite, postcss, hls.js, lucide-react, @tanstack/react-query, anthropic).

# Release v0.4.3

## Release Name: Context Exchange

### Notes:
- **Feature:** Backend<->Deck context exchange protocol, phases 1-2 -- the backend's `DayContext` now flows down to the Deck launcher, and the Deck's device signals (battery/charging/DND/headset/network/foreground app) flow up, so household-awareness state and device state stop being independently re-derived on each side.
- **Feature:** `POST /api/context/notification-event` -- lets the Deck report spoken notifications back to the backend for context-aware follow-up behavior.
- **Feature:** Geofence-driven SA-12 household-events producer, plus structured `device-control` and `routine-executed` household events, feeding transition learning.
- **Feature:** Device-location reporting pipeline, backend Phase 1 (coarse, foreground-only, opt-in, per-device).
- **Feature:** `DELETE /api/iot/devices/{id}` to remove a synced smarthome device that no longer exists in Home Assistant.
- **Feature:** Scheduled 15-minute Google Calendar sync daemon.
- **Fix:** Geofence radius was smaller than the real GPS fix accuracy, causing false "left home" events.
- **Fix:** Home Assistant devices are now marked online unless HA explicitly reports them unreachable, instead of reading stale state as offline.
- **Fix:** Presence tracking no longer reads the user row by a stale index.
- **Fix:** Calendar cards render times in the household's timezone instead of UTC.
- **Fix:** The Nexus frontend renders every SA card the backend sends instead of a hardcoded cap of 9.
- **Fix:** Frontend migrated to Tailwind v4, lottie-react v3, and ESLint v9 flat config.
- **Fix:** Docker socket availability is re-checked periodically instead of only once at boot.
- **Retention:** SA event-log tables (`household_events`, `attention_telemetry_history`, `card_interactions`, `device_location_history`) retained for 2 years, moved to DB-native MySQL `EVENT`s instead of a Python delete loop, with daily growth tracking; `card_interactions` is now bounded.
- **Chore:** Dependency updates across services (alembic, pydantic, cryptography, zeroconf, autoprefixer).

# Release v0.4.2

## Release Name: Unified Day Context

### Notes:
- **Feature:** Time-of-day awareness unified behind one `DayContext` (`common/day_context.py`) -- feeds the speak mute gate, the LLM greeting prompt, arrival greetings, and the idle-quip wind-down. Fixes ALFR3D greeting "good morning" at 22:00.
- **Feature:** Nexus quick-controls panel -- up to 10 favorited smarthome devices as compact toggle/dial tiles opened from the Socket menu, with full device controls reachable from a tile.
- **Feature:** Matrix and Graphite UI themes added, alongside the existing Cyan/Navy, Amber/Charcoal, and Light/Teal themes.
- **Feature:** The owner can set a preferred form of address, surfaced in the web UI.
- **Fix:** Concurrent auth refresh calls are now deduped, stopping spurious idle logouts.
- **Fix:** Nexus quick-controls no longer shows live controls for offline smarthome devices.
- **Fix:** Personality verbal-tics and no-LLM quip substitution are now gated to roughly 1 in 8 utterances instead of firing on every speak.
- **Fix:** The speak service now recovers automatically from a hung Kafka consumer.
- **Fix:** `alfr3d.service` retries on transient boot-time `docker compose` failures instead of failing the boot outright.
- **Fix:** CI's migration-head-revision check no longer hardcodes a specific revision.
- **Fix:** The Nexus UI's version tooltip now reads the real shipped version instead of falling back to a stale hardcoded default.
- **Chore:** Dependency updates across services (cryptography, recharts, zeroconf, orjson, pymysql, anthropic, requests, aioesphomeapi, postcss-selector-parser, vite-plugin-svgr).

# Release v0.4.1

## Release Name: Real-Time ESPHome

### Notes:
- **Feature:** ESPHome Phase 5 -- persistent, auto-reconnecting `subscribe_states()` push replaces the 15-minute poll as the primary state source for accepted nodes, using aioesphomeapi's `ReconnectLogic` on a dedicated background thread. The old poll keeps running as a reconciliation fallback. Not yet exercised against a real ESPHome device.

# Release v0.4.0

## Release Name: Full Spectrum Awareness

### Notes:
- **Feature:** Self-hosted OSRM routing + leave-by travel guidance (SA-6) replacing the removed Google Maps dependency — Phase 0-2 built and live-verified against real production hardware; routing container now running.
- **Feature:** Structured card payload (SA-5) — situational-awareness cards now carry additive typed `data` fields alongside display `content`, migrated end-to-end in the backend and, in a same-day alfr3d_deck follow-up, across all 8 launcher parsers.
- **Feature:** Durable household event log (SA-11), card feedback loop & suppression (SA-1), launcher attention-telemetry history (SA-2), and calendar conferencing metadata (SA-7).
- **Feature:** Shared per-cycle context frame (SA-4) and presence-transition departure-anomaly detection (SA-3).
- **Feature:** Entity baselines generalized to per-resident/household subjects, plus two new rhythm-break-anomaly deviation types (SA-10) — live-verified, caught a real MySQL ONLY_FULL_GROUP_BY bug.
- **Investigated, correctly stopped:** SA-9 (ESPHome sensors) and SA-8 (BLE presence) at Phase 0 — no real hardware to validate against this pass. SA-12 (transition learning) stopped at Phase 0 — not enough real household_events history to mine yet.
- 19 `DISPLAY_RULES` now registered (was 16). Migrations 0027–0035.

# Release v0.3.0

## Release Name: Behavioral Signals

### Notes:
- **Feature:** Household composition awareness — a new situational-awareness card reporting which household members' claimed devices are online, with an elevated, security-relevant priority when an unclaimed/unknown device is on the network.
- **Feature:** Rhythm-break anomaly cards — a new `entity_baselines` table and scheduled job reconstruct each device's typical on/off rhythm from history, and a new check fires only on a genuine deviation from it (e.g. a light on well past its usual hours).
- **Feature:** Cross-surface continuity card — offers to pick up where you left off (paused music, an edited routine, a reported launcher session), fed by a new `POST /api/context/surface-state` endpoint and a `routines.updated_at` column. Also fixed `check_now_playing()` never persisting a play→pause transition, so pausing previously left no signal behind at all.
- **Feature:** Attention telemetry — new `POST /api/context/attention-telemetry` endpoint backing two new cards: `check_attention_focus()` (a measured, evidence-based focus signal from window-switching behavior, additive alongside the existing calendar-based `focus_needed`) and `check_wind_down_signal()` (a late-night, high-screen-time suggestion — informational only, no auto-actuation of lights/media).
- **Fix:** Self-awareness — ALFR3D's own TTS now pronounces its name "Alfred" instead of reading the leetspeak literally, and no longer announces itself coming online like a household member.
- **Refactor:** Removed the Google Maps Directions travel-guidance integration (required a paid API tier the household isn't using), replaced with a local, no-API "Open Maps" hand-off from the launcher's calendar view. See `todo_free_routing_alternatives.md` for a free/self-hosted routing replacement, not yet built.

# Release v0.2.0

## Release Name: Multi-Camera Registry

### Notes:
- **Feature:** Camera streaming now reads from the device registry instead of a single global `STREAM_CAMERA_URL` env var — any device with `device_type = 'camera'` and a `stream_url` set (via Domain → Devices) can be streamed, and the Nexus camera panel lets you select/toggle between all configured cameras.
- **Feature:** Added ESPHome as a local-only, always-on IoT provider (mDNS discovery + Noise-encrypted native API), running in parallel with whichever of Home Assistant/SmartThings is set as the default provider.
- **Fix:** Camera stream panel showing "stream unavailable"/a black rectangle — nginx's CSP had no `media-src` directive, so `blob:` URLs (used by hls.js for playback) fell back to the `default-src 'self'` policy and were blocked.
- **Security:** `stream_url` (which embeds RTSP credentials) is write-only through the API — `GET /api/devices` and its websocket broadcast only ever expose a `has_stream` boolean, never the raw URL.

# Release v0.1.8

## Release Name: Situational Awareness Registry

### Notes:
- **Feature:** Situational-awareness engine rebuilt around a rule registry (`DISPLAY_RULES` in `alfr3ddaemon.py`) instead of a fixed check list, so new card types register without hardcoding their slot.
- **Feature:** Added `mood` (ambient day/time energy read), `focus_needed` (heads-up when a call-like event is starting soon), and `weather_advisory` (forward-looking rain warning) cards.
- **Feature:** Added a `travel` card with leave-by time and estimated fuel cost for the next address-bearing calendar event, via the Google Maps Directions API; falls back to no travel card (event still shows as a plain listing) when a destination, API key, or route can't be resolved.
- **Feature:** Real OpenWeatherMap forecast integration (`get_forecast()`) backing the new rain advisory, replacing the prior stub.
- **Fix:** Card display cap now tracks the number of registered rules instead of a hardcoded slice, which previously could silently drop lower-priority cards (e.g. weather) once enough higher-priority cards fired in the same cycle. Frontend cap kept in sync with the backend registry size.

# Release v0.1.3

## Release Name: WebSockets Support

### Notes:
- **Feature:** Added WebSockets support (PR #44).
- **Security:** Updated dependencies to address security issues.
- **Dependencies:** Bumped various dependencies for improved performance and security.
