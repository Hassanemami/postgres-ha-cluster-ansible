# postgres_ha

Use this role through the [root playbook](../../site.yml). Follow the
[quick start](../../README.md#quick-start) to configure the inventory,
install collections, and set up the vault.

## Requirements

- Debian/Ubuntu or RHEL/Rocky/AlmaLinux hosts with Python, SSH and sudo.
- One host for `deployment_mode: single_node`. The role configures
  PostgreSQL, PgBouncer and the enabled backup and monitoring services.
- Three or more hosts in an odd-sized inventory for `deployment_mode: cluster`.
  Every host runs etcd, Patroni and PostgreSQL. Choose `connection_mode: haproxy`
  for HAProxy with PgBouncer or `connection_mode: pgcat` for PgCat.
- Install all collections from [requirements.yml](../../requirements.yml),
  including `community.crypto` for pgBackRest SSH keys. On Debian-family
  systems the role installs `python3-debian` for PGDG repository setup.

## Validate a deployment

From the repository root, run `ansible-playbook validate.yml --ask-vault-pass`
using the same inventory and variables as the deployment. The
[validation playbook](../../validate.yml) checks SSH and sudo access,
inventory addresses, required secrets, local files and HTTP sources.
It leaves services unchanged. The main playbook repeats these checks
before installing packages.

Set `pg_version` in `group_vars/all/vars.yml`. Passing `-e pg_version=auto`
overrides the version discovered by the role and prevents installation.

## Role variables

All tunables live in `defaults/main.yml` and are documented there. Notable
ones:

| Variable | Default | Purpose |
|---|---|---|
| `keepalived_enabled` | `false` | Enable a floating address for the cluster proxy. See [Keepalived setup](../../docs/keepalived.md). |
| `keepalived_vip` | `""` | Reserve an unused IPv4 address on the shared subnet before enabling Keepalived. |
| `pg_version` | `auto` | PostgreSQL major version. `auto` detects the newest one PGDG offers on a node's first run and then pins it (see below); set a number (e.g. `18`) to skip detection |
| `etcd_version` | `v3.6.14` | etcd release to install. Pinned on purpose - set `latest` to always fetch the newest GitHub release instead |
| `auto_update_packages` | `false` | when true, every run upgrades PostgreSQL (within its pinned major), Patroni, PgBouncer and HAProxy to the newest package available. Off by default so re-running the playbook to change one setting doesn't also upgrade a live cluster |
| `pgbackrest_cluster_aware` | `true` | stanza lists every node (needed for backup-standby / remote restore) and the role distributes `postgres` SSH keys to make that work |
| `pgcat_version` | `v1.2.0` | Release tag for source builds. A supplied binary must match the target architecture. |
| `pgcat_pool_size` | `20` | Connections per configured PgCat user in each pool. Budget for all instances. |
| `pgcat_binary_src` | `""` | path on the control node to a prebuilt PgCat binary; set this instead of building Rust on the database nodes |
| `pg_hba_extra_networks` | `[]` | extra CIDRs allowed to reach PostgreSQL |
| `pg_memory_budget_percent` | `70` | % of RAM Patroni is allowed to plan around |

### How versioning works

- **PostgreSQL major version**: on a node's first run, the role asks the
  PGDG repository for the highest `postgresql-XX` it offers and writes that
  number to `/etc/postgres-ha-pg-version` on the host. Every later run reads
  that file instead of re-detecting, so a future PGDG release never gets
  pulled onto an already-running cluster by surprise - bumping a running
  cluster to a new major version is a manual operation (`pg_dumpall` /
  `pg_upgrade` or logical replication). The marker takes precedence over `pg_version`. Coordinate any marker
  changes with the actual data migration and recovery plan.
- **PostgreSQL minor/patch, Patroni, PgBouncer, HAProxy**: installed with
  `state: present` by default, i.e. installed once and left alone. Set
  `auto_update_packages: true` to install with `state: latest` on every run
  instead - convenient for a lab, risky on a live cluster, since an
  unrelated re-run then also upgrades and restarts these services.
- **etcd**: fetched from GitHub releases and pinned to `etcd_version`.
  etcd's release notes call out behaviour changes across minor series
  (3.5 → 3.6 → 3.7), so upgrade one step at a time and test a rolling
  upgrade off production first. `etcd_version: latest` restores automatic
  tracking if you want it.

## Secrets

Copy the [vault template](../../group_vars/all/vault.yml.example) for a
new installation. Generate independent secrets, for example with
`openssl rand -hex 24`. Encrypt the populated file with Ansible Vault.

| Enabled feature | Required vault entries |
|---|---|
| All deployments | `vault_postgres_superuser_password` |
| Cluster | `vault_postgres_replicator_password`, `vault_postgres_rewind_password` |
| Patroni REST authentication or HAProxy stats | `vault_patroni_restapi_password` |
| Standalone or HAProxy | `vault_pgbouncer_password` |
| Monitoring with postgres_exporter enabled | `vault_exporter_password` for the `postgres_exporter` database role |
| Keepalived | `vault_keepalived_auth_pass` of up to eight characters, e.g. generated with `openssl rand -hex 4` |
| PgCat | `vault_pgcat_admin_password` and an application credential for each pool user |
| Provisioned users | The vault variable named by each `postgres_users[].password_var` |

## Behaviour on deployment and reruns

- The role waits for a running Patroni leader before provisioning databases.
  Once Patroni owns a data directory, Debian configuration templates skip
  its managed files. Use the role variables for changes to dynamic settings.
- Each pgBackRest configuration assigns `pg1` to the local host so that a
  promoted standby can archive WAL. Stanza creation runs serially to avoid
  competing locks. A failed archive check stops the play.
- PgCat refreshes its routing table on a timer and on role changes. The
  unprivileged callback signals a systemd path unit. The privileged helper
  renders the configuration without sharing the credential file with Patroni.

## Known limitations / things to review before production

- **TLS is off for etcd and the Patroni REST API** (`etcd_tls_enabled`,
  `patroni_restapi_tls_enabled`, both `false`), and this role does not run a
  CA. Plain-HTTP etcd means whoever reaches port 2379 owns your cluster
  state.
- **PostgreSQL's own certificate is self-signed** unless you set
  `pg_ssl_cert_file` / `pg_ssl_key_file`. The role generates a pair (in
  `pg_ssl_self_signed_dir`) because `ssl = on` without a certificate is a
  hard startup failure - but self-signed only encrypts, it proves nothing
  about server identity, so clients cannot meaningfully use
  `sslmode=verify-full` against it. `pg_require_ssl` is also `false` by
  default, so non-TLS connections are still accepted.
- **The pgBackRest repository is on the database host itself**
  (`pgbackrest_repo_type: posix`). A backup on the same machine as the
  database is not a backup - set `pgbackrest_repo_type: s3` (or point
  `pgbackrest_repo_path` at off-host storage) for real durability, and
  restore-test it.
- **PgCat's client-facing auth is MD5, not SCRAM**, and everything inside an
  explicit `BEGIN`/`COMMIT` goes to the primary. See [the PgCat guide](../../docs/PGCAT.md) before
  choosing `connection_mode: pgcat`.
- **Test recovery in your own network.** The [lab checks](../../README.md#deployment-test-coverage)
  covered planned database switchovers and proxy outages. Rehearse an
  unexpected leader loss and a restore before relying on the cluster.

## Example playbook

```yaml
- hosts: all
  become: true
  any_errors_fatal: true
  roles:
    - postgres_ha
```

## License

GPL-3.0
