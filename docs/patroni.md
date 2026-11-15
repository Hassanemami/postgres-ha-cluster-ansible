# Patroni

Patroni owns PostgreSQL's actual runtime parameters - the `postgresql.conf`
you'd normally edit by hand is instead generated from this file's
`bootstrap.dcs.postgresql.parameters` block on every node consistently.

| Setting | Variable | Notes |
|---|---|---|
| Cluster name | `patroni_scope` | Must be identical on every node; it's the etcd key prefix. |
| Leader TTL | `patroni_ttl` (30s) | How long a leader lock is valid without renewal before another node can take over. Lower = faster failover, more sensitive to network blips. |
| HA loop interval | `patroni_loop_wait` (10s) | How often Patroni re-evaluates cluster state. |
| DCS request timeout | `patroni_retry_timeout` (10s) | How long Patroni waits on an etcd request before giving up. |
| Sync replication | `patroni_synchronous_mode` (`quorum`) | `off` / `on` / `quorum`. Quorum-based sync tolerates one sync replica failing without losing durability guarantees; classic `on` sync mode does not. |
| Strict sync | `patroni_synchronous_mode_strict` (`true`) | If true, writes **block** when no sync replica is available, instead of silently falling back to async (and risking data loss on failover). |
| Failsafe mode | `patroni_failsafe_mode` (`true`) | Keeps the leader serving writes if etcd becomes unreachable but the leader can still see all members directly. |
| Watchdog | `patroni_watchdog_mode` (`automatic`) | `off` / `automatic` / `required`. Fencing: resets the host if Patroni stops responding. `required` refuses to promote without a working watchdog device. |
| Max lag before failover eligible | `patroni_maximum_lag_on_failover` (1MB) | A replica lagging more than this many bytes of WAL will not be considered for promotion. |
| REST API auth | `patroni_restapi_auth_enabled` (`true`) | HTTP basic auth on the unsafe endpoints (switchover/failover/restart). |
| Memory-derived settings | `pg_memory_budget_percent`, `pg_shared_buffers_percent`, `pg_effective_cache_size_percent`, `pg_work_mem_percent` | Computed once per host from `ansible_memtotal_mb` in `tasks/patroni.yml` - not hardcoded megabyte values, so the same config scales across differently-sized nodes. |
| pg_hba rules | (generated) | `scram-sha-256` for every network connection; local socket uses OS `peer` auth. No `trust`, no `0.0.0.0/0`. Add extra allowed networks via `pg_hba_extra_networks`. |

Full list of PostgreSQL GUCs set here: connection limits, WAL/checkpoint
tuning, autovacuum aggressiveness, `pg_stat_statements` +
`auto_explain` for observability, and logging. Read the template directly
for exact values - it's the single source of truth, this table only covers
the settings you're likely to actually change.

## Changing dynamic configuration after bootstrap

Everything in the table above lives under Patroni's `bootstrap.dcs` key.
**That key is only ever written to etcd once, at the very first bootstrap
of the cluster.** After that, etcd is authoritative for these values, not
`config.yml` on disk - so changing, say, `patroni_synchronous_mode` or
`pg_max_connections` in `group_vars` and re-running the playbook rewrites
`config.yml` and restarts Patroni on every node, but the *running* cluster
keeps using whatever is still stored in etcd. This is normal, documented
Patroni behavior (it's what lets `patronictl edit-config` make a live
change without reprovisioning), not a bug in Patroni - but it does mean a
plain re-run is not enough for this class of setting on an already-bootstrapped
cluster.

This role handles that automatically: `tasks/patroni_dcs_sync.yml` runs on
every play (cluster mode only, on the current leader), renders
`templates/_patroni_dcs.yml.j2` - the same partial `config.yml.j2` includes
at bootstrap, so the two can never drift apart - and `PATCH`es it straight
into Patroni's REST API (`/config`). Patroni merges the patch into the live
dynamic configuration and no-ops a patch that changes nothing, so this is
safe and idempotent on every run. In practice this means: change a value in
`group_vars`, re-run `site.yml`, and the live cluster actually picks it up -
no manual `patronictl edit-config` needed.

The one thing this does *not* give you is a rolling restart: some GUCs
(e.g. `shared_buffers`, `max_connections`, `shared_preload_libraries`) are
`postmaster`-context and only take effect after PostgreSQL itself restarts,
not just Patroni's config reload. Patroni will show `pending_restart: true`
for affected nodes after the sync; restart them one at a time yourself
(`patronictl restart <cluster> <member>`) to pick the change up without an
unplanned failover.

## The `rewind_user` role

`use_pg_rewind: true` means a demoted former primary rewinds against the
new leader instead of taking a full base backup after a failover - much
faster recovery, especially on a large data directory. Patroni's own
bootstrap only ever creates two roles automatically: `postgres`
(superuser) and `replicator`. It does **not** create the `rewind_user` role
referenced in `postgresql.authentication.rewind`, even though it's
Patroni's own config telling it to authenticate as that user.
`tasks/pg_rewind_user.yml` creates it explicitly, on the leader, right
after bootstrap - a dedicated, non-superuser role (not a reuse of the
superuser password) with just the four function grants pg_rewind needs on
PostgreSQL 11+ (`pg_ls_dir`, `pg_stat_file`, `pg_read_binary_file` x2). Its
password lives in its own vault variable, `vault_postgres_rewind_password`,
separate from `vault_postgres_superuser_password`.
