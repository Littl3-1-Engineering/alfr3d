# Host health monitoring dashboard

## Status: 🔲 Planned, not started (added 2026-12-28)

## Goal

A more comprehensive dashboard for the health of the machine ALFR3D runs on, in one place.

## What exists today (starting points)

- Container health panel: `services/service_frontend/src/components/ContainerHealth.jsx`,
  `services/service_api/routes/containers.py`
- Disk, lake and database growth: `sa/disk.py`, the `check_disk_health` card, `setup/host_usage.sh`,
  `sa_storage_metrics` (see [todo_disk_and_lake_monitoring](sa/todo_disk_and_lake_monitoring.md))
- Learner fit and TLS certificate health: `services/service_api/routes/health.py`

## To scope before building

- [ ] Which signals to show: CPU, memory, temperature, disk, network, uptime, containers, backups,
      certificates, learner fits
- [ ] How much history to keep, and which trends to chart
- [ ] Where it lives in the web interface, and whether the Deck shows any of it
- [ ] Which signals should also raise a situational-awareness card
