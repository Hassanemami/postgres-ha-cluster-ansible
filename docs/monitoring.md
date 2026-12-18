# Monitoring

- Patroni exposes Prometheus-format metrics natively at
  `http://<node>:8008/metrics` - no extra component needed.
- etcd exposes its own metrics on `etcd_metrics_port` (2381), separate from
  the client port.
- `postgres_exporter` (installed from GitHub releases, version pinned via
  `postgres_exporter_version`) covers PostgreSQL internals: replication
  lag, table/index bloat estimates, connection counts,
  `pg_stat_statements`. It connects using a dedicated `postgres_exporter` role
  granted the built-in `pg_monitor` role - read-only access to stats views,
  not superuser.

## Verify a scrape

The role pins `postgres_exporter_version` to `0.21.1`. Set
`vault_exporter_password` to a separate password when monitoring and
the exporter are enabled. The role applies password changes on the primary
and restarts the exporter when its binary or configuration changes.

Check each database host, including the standbys. With the default port,
run the following command on the host.

```bash
curl -fsS http://127.0.0.1:9187/metrics |
  grep -E '^pg_(up |exporter_last_scrape_error |scrape_collector_success)'
```

Expect `pg_up 1`, `pg_exporter_last_scrape_error 0` and a value of `1`
for each enabled collector. A working connection can still produce
incomplete metrics. For example, version 0.15.0 queried a missing
`checkpoints_timed` column on PostgreSQL 19 and reported replication
slot errors on standbys.

If the check fails, inspect the service log for the collector name and
database error.

```bash
sudo journalctl -u postgres_exporter --since "10 minutes ago" --no-pager
```
