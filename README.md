# PostgreSQL HA Cluster (Patroni + etcd + HAProxy/PgCat + PgBouncer)

Choose one deployment for a fresh inventory. The role installs the components
for that mode. Switching modes skips unused tasks and can leave previously
installed services running. Plan migrations and retire old listeners explicitly.

| Deployment | Inventory | Application endpoint |
|---|---|---|
| `single_node` | One host | PostgreSQL on `5432` or PgBouncer on `6432` |
| `cluster` + `haproxy` | Odd number of hosts, at least three | HAProxy on `5000` for writes and `5001` for reads, backed by PgBouncer |
| `cluster` + `pgcat` | Odd number of hosts, at least three | PgCat on `6433` with a pool per application database |

```
                    Client
                      │
        ┌─────────────┴──────────────┐
        │ connection_mode:            │ connection_mode:
        │ pgcat (port 6433)           │ haproxy (ports 5000/5001/...)
        ▼                             ▼
      PgCat                       HAProxy  (routes by role via Patroni's REST API)
   (SQL-aware,                        │
   per-statement                      ▼
    routing)                     PgBouncer  (pooling, one instance per node)
        │                             │
        └──────────────┬──────────────┘
                        ▼
                  PostgreSQL  (managed by Patroni)
                        ▲
                        │  leader election / config distribution
                        ▼
                      etcd  (3+ node cluster)

  deployment_mode: single_node instead skips everything above etcd/Patroni:
  Client → PgBouncer (optional) → PostgreSQL, one instance, no failover.
```

## Layout

```
.
├── validate.yml             # read-only deployment checks
├── ansible.cfg              # sane defaults (inventory path, retry files off, ...)
├── site.yml                 # top-level playbook
├── cleanup.yml              # full teardown (see "Tearing everything down")
├── requirements.yml         # required Ansible collections
├── inventory/hosts.yml      # your cluster's hosts - edit this
├── group_vars/all/
│   ├── vars.yml             # non-secret cluster-wide settings
│   └── vault.yml.example    # copy -> vault.yml, fill in, then ansible-vault encrypt
├── plan.py                  # interactive wizard: sets deployment_mode/connection_mode + inventory
├── docs/
│   ├── PLANNING.md          # deployment_mode / connection_mode decision guide
│   ├── CONFIGURATION.md     # full settings reference for every component
│   ├── PGCAT.md             # deep dive on query-level read/write splitting
│   ├── offline-and-mirrors.md  # running behind a filtered network / mirrors
│   └── troubleshooting.md   # failures seen in real runs, and their fixes
├── examples/                # runnable app connection snippets
├── tests/                   # planner and template tests run in CI
└── roles/postgres_ha/       # the actual role (see roles/postgres_ha/README.md)
```


## Supported operating systems

The role detects `ansible_os_family` and branches automatically - you don't
configure anything:

| | Debian family | RedHat family |
|---|---|---|
| Distros | Debian, Ubuntu, ... | RHEL, CentOS, Rocky, AlmaLinux, ... |
| Package manager | `apt` | `dnf` |
| PostgreSQL repo | `apt.postgresql.org` | `pgdg-redhat-repo` RPM (+ `dnf module disable postgresql` on EL8/9) |
| Data directory | `/data/postgresql/<ver>/main` | `/var/lib/pgsql/<ver>/data` |
| Binaries | `/usr/lib/postgresql/<ver>/bin` | `/usr/pgsql-<ver>/bin` |
| Config files | `/etc/postgresql/<ver>/main` (role deploys them) | inside the data dir (Patroni writes them) |
| Packaged service | `postgresql@<ver>-main` | `postgresql-<ver>` |
| PgBouncer runs as | `postgres` | `pgbouncer` |
| firewalld / SELinux | n/a | handled (`manage_firewall`, `manage_selinux`) |

You can mix both families in the same inventory - each host gets the right
packages and paths. The per-family values live in
`roles/postgres_ha/vars/Debian.yml` and `roles/postgres_ha/vars/RedHat.yml`.

Note that etcd is installed from upstream GitHub release tarballs on *both*
families, since neither ships a current etcd package.

## Planning your deployment

Two variables decide the entire shape of the deployment - see the top of
`roles/postgres_ha/defaults/main.yml` for the full explanation, or
**[docs/PLANNING.md](docs/PLANNING.md)** for a guided decision walkthrough:

- **`deployment_mode`**: `single_node` (one plain PostgreSQL instance - no
  etcd/Patroni/watchdog/keepalived/HAProxy/PgCat, just PgBouncer + backups
  + monitoring; simplest option, good for dev/staging or a first
  deployment) or `cluster` (full Patroni + etcd HA across 3+ nodes).
- **`connection_mode`** (cluster only): `haproxy` (classic dual-port
  read/write split, full SCRAM auth) or `pgcat` (one smart endpoint,
  automatic per-query routing - replaces HAProxy's read/write listeners
  *and* PgBouncer entirely, see docs/PGCAT.md).

Run the interactive wizard to set these (and generate your inventory)
without hand-editing YAML:

```bash
./plan.py
```

The wizard updates `inventory/hosts.yml` and `group_vars/all/vars.yml`.
Declining an inventory overwrite leaves both files unchanged. Each node
needs a distinct IPv4 address. The optional VIP must also be distinct.
Running the planner without a VIP clears the previous VIP and disables
Keepalived. You can also edit both files directly.

## Quick start

Run from the repository root. Start with new hosts and an SSH account
that can use sudo. Install Ansible on the controller, then run

```bash
ansible-galaxy collection install -r requirements.yml
python3 plan.py
```

The planner edits [the inventory](inventory/hosts.yml) and
[deployment settings](group_vars/all/vars.yml). You can edit them directly.
Replace the example addresses, set the SSH user, and check these choices
before the first run.

- **Cluster networking**. The sample uses node addresses. For a floating IPv4
  address, reserve an unused address outside DHCP on the same subnet, set
  `keepalived_enabled: true` and `keepalived_vip`, and allow VRRP between
  nodes. Use an eight-character VRRP password in the vault.
- **Application access**. Uncomment and adapt `postgres_users` and
  `postgres_databases` if Ansible should provision your application.
  PgCat requires both lists. Set `pgcat_binary_src` to an absolute path on
  the controller or explicitly enable `pgcat_build_from_source`.
- **Secrets**. For a new deployment, create the vault once. Keep an existing
  vault and edit it with `ansible-vault edit` on subsequent runs.

```bash
cp -n group_vars/all/vault.yml.example group_vars/all/vault.yml
chmod 600 group_vars/all/vault.yml
${EDITOR:-vi} group_vars/all/vault.yml
ansible-vault encrypt group_vars/all/vault.yml
```

Replace the placeholders for every enabled service. Monitoring uses
`vault_exporter_password`. Clusters also need the replication and rewind
passwords. The [role guide](roles/postgres_ha/README.md#secrets) lists
the remaining requirements.

```bash
ansible-playbook validate.yml --ask-vault-pass
ansible-playbook site.yml --ask-vault-pass
```

The first command checks SSH, privilege escalation, settings and remote
HTTP sources without installing services. The deployment repeats these checks.
On Debian and Ubuntu, make sure `apt update` works without installation media.
Disable stale CD-ROM entries if the installer left them behind. For restricted
networks, configure [mirrors](docs/offline-and-mirrors.md) before validation.

Add `--ask-pass` for SSH password login and `--ask-become-pass` when sudo
prompts for a password. Run the full playbook first. Some tagged tasks
depend on facts computed earlier in a full run.

### Verify the deployment

On a cluster node, check that exactly one member is the leader and that
the other members are streaming. Use the same commands after a planned
switchover and check the application endpoints again.

```bash
sudo -u postgres patronictl -c /etc/patroni/config.yml list
sudo -u postgres psql -Atc "SELECT application_name, state, sync_state FROM pg_stat_replication"
```

On the current primary or standalone host, use your configured stanza name
and check that a full backup exists. The default name is `postgres-cluster`.

```bash
sudo -u postgres pgbackrest --stanza=postgres-cluster check
sudo -u postgres pgbackrest --stanza=postgres-cluster info
```

A successful archive check alone does not create a backup. If needed, take
the first one with `sudo -u postgres pgbackrest --stanza=postgres-cluster --type=full backup`.
Local repositories have separate histories. Check the new primary after a
switchover and rehearse a restore on an isolated host.

### Deployment test coverage

The lab used Ubuntu 24.04, PostgreSQL 19 and Ansible Core 2.18. We ran
cleanup between deployments. OS prerequisites and package caches remained
on the hosts. All three deployments passed full backup and pgBackRest
verification checks.

| Deployment | Application and availability checks |
|---|---|
| Single node | Direct TLS and PgBouncer connections, transaction writes and rollback |
| Three nodes with PgCat | Prebuilt PgCat binary, writes through the VIP, proxy outage and planned Patroni switchover |
| Three nodes with HAProxy and PgBouncer | Primary and replica routing, writes through the VIP, proxy outage and planned Patroni switchover |

Both clusters moved the VIP to another node when the active proxy stopped.
After the database switchover, both standbys resumed streaming. See the
[VIP test procedure](docs/keepalived.md) and [application checks](examples/README.md#check-routing).

CI checks the planner, YAML, playbook syntax and rendered templates.
It does not deploy live hosts. The lab did not cover Red Hat systems,
PgCat source builds, sudden loss of the database leader or a full restore.

## Version policy

Nothing upgrades itself behind your back by default:

- PostgreSQL, Patroni, PgBouncer and HAProxy are installed with
  `state: present` - installed once, then left alone. Set
  `auto_update_packages: true` to install with `state: latest` on every
  run instead; understand that this means a re-run to change one setting
  also upgrades and restarts those services on a live cluster.
- etcd is pinned by `etcd_version` (currently `v3.6.14`). Set it to
  `latest` to track the newest GitHub release, but note that etcd's minor
  series (3.5 → 3.6 → 3.7) have their own upgrade paths - step through
  them deliberately.
- PostgreSQL's *major* version (e.g. 16 vs. 18) is auto-detected on a
  node's first run and then pinned to a marker file on that host, so
  re-running the playbook never attempts a surprise major-version upgrade
  on a live cluster - see `roles/postgres_ha/README.md` for details on how
  to move to a new major version on purpose.
- **PgCat** is pinned to `v1.2.0` and, by default, is *not* built on
  the database nodes at all: set `pgcat_binary_src` to a binary you built
  elsewhere, or opt into on-host building with
  `pgcat_build_from_source: true`. See docs/PGCAT.md.

If your hosts sit behind a filtered network or cannot reach some of these
sources, see **[docs/offline-and-mirrors.md](docs/offline-and-mirrors.md)** -
every download URL is a variable, and preflight checks reachability before
installing anything.


## Features and operational trade-offs

These are the things a bare Patroni tutorial leaves out, and the reason the
earlier version of this repo was not safe to run in production:

| Area | What's configured | Why it matters |
|---|---|---|
| **Backups** | pgBackRest: WAL archiving, scheduled full/diff backups via systemd timers, retention, `stanza-create` + verification | The previous `archive_command` was `/bin/true`. Replicas are not a backup - they replicate `DROP TABLE` too. Without this there is no PITR and no recovery from logical corruption. |
| **Fencing** | Watchdog (softdog or hardware), armed by Patroni before promotion | If Patroni hangs or is OOM-killed, PostgreSQL can keep accepting writes after its leader lease expired. The watchdog resets the box instead. Last line of defence against split-brain. |
| **DCS failsafe** | `failsafe_mode: true` | Without it, losing etcd takes the whole cluster read-only even when every database node is healthy. With it, the leader keeps serving writes while it can reach all members. |
| **REST API auth** | HTTP basic auth on unsafe endpoints | Previously anyone who could reach port 8008 could `POST /switchover` and fail over your production cluster. GET stays open so HAProxy health checks still work. |
| **No `trust` auth** | `peer` for local socket, `scram-sha-256` everywhere else | The old `pg_hba.conf` had `trust` lines and a `0.0.0.0/0` rule. |
| **Single endpoint** | Optional [Keepalived VIP](docs/keepalived.md) with a TCP check for HAProxy or PgCat | Otherwise HAProxy on one node is a single point of failure and clients must know every node's address. |
| **etcd durability** | Raised backend quota, periodic auto-compaction, weekly staggered defrag timer, alarm disarm | etcd's DB never shrinks by itself. Hitting the default 2GB quota trips a NOSPACE alarm, which takes Patroni read-only. |
| **Data safety** | `remove_data_directory_on_rewind_failure: false`, `data-checksums` at initdb | Never let automation wipe the only copy of unreplicated data. |
| **Host tuning** | THP disabled (persisted via systemd unit), `vm.overcommit_memory=2`, swappiness, dirty ratios, `nofile` limits | THP causes latency spikes; overcommit settings stop the OOM killer choosing the postmaster and taking down the whole instance. |
| **Monitoring** | Patroni `/metrics`, etcd metrics port, postgres_exporter with the `pg_monitor` role | You cannot operate what you cannot see. Uses `pg_monitor`, not superuser. |
| **Query-level routing** | PgCat, parsing every query and splitting SELECT/write traffic automatically over one connection | HAProxy alone can only split by connection, not by statement - fine for apps willing to manage two pools, but many high-throughput apps want this handled for them. See docs/PGCAT.md. |
| **Preflight checks** | Node count, duplicate addresses, secrets, VIP, PgCat binary and download URLs | Catches the mistakes that are painful to debug after the cluster is half-built. |

### Things you still must decide

- **Watchdog mode** defaults to `automatic` (arm it if available, carry on if
  not). The stricter `required` refuses to promote a node that can't arm the
  watchdog - correct for enterprise, but verify `/dev/watchdog` works on every
  node first, because it will hard-reset the host on failure.
- **`synchronous_mode_strict: true`** means writes **block** when no sync
  standby is available. That is deliberate - it is the difference between an
  outage and silent data loss - but confirm it matches your durability policy.
- **Transport security**. PostgreSQL enables TLS by default but accepts plaintext.
  The default etcd and Patroni REST listeners use HTTP. This role does not run a CA. Point them at real
  certificates before going to production; plain-HTTP etcd means anyone who
  reaches port 2379 owns your cluster state.
- **pgBackRest repo is local by default** (`posix`). A backup on the same
  host as the database is not a backup. Set `pgbackrest_repo_type: s3` (or
  point `repo1-path` at off-host storage) for real durability.
- **Restore drills.** Backups you have never restored are not backups. Test
  `pgbackrest restore` on a throwaway host on a schedule.


## Connecting your application

Use an application account and database that already exist. The examples
below use placeholders. The default PgBouncer and PgCat client listeners
do not configure TLS. HAProxy passes TCP through to PgBouncer. Use a
trusted encrypted network or configure listener TLS before sending
credentials over untrusted networks. See the [examples](examples/README.md)
for client settings and routing checks.

### single_node

```
postgresql://app_user:secret@<host>:5432/app?sslmode=require
# or, pooled through PgBouncer:
postgresql://app_user:secret@<host>:6432/app?sslmode=disable
```

One instance, no routing decisions to make.

### cluster with connection_mode: haproxy (the default)

| What you want | Connect to | Port | Goes to |
|---|---|---|---|
| Writes (INSERT/UPDATE/DELETE/DDL) | VIP or any node | `5000` | current primary only, via PgBouncer |
| Reads (SELECT) | VIP or any node | `5001` | round-robin across healthy replicas, via PgBouncer |
| Reads that must include the sync replica | VIP or any node | `5002` | quorum members in quorum mode, otherwise synchronous replicas |
| Reads where any lag is acceptable | VIP or any node | `5003` | async replicas only |
| Cluster status / stats page | any node | `7000` | HAProxy's stats UI (HTTP basic auth) |

HAProxy checks Patroni for each backend. In the default quorum mode,
`5002` checks `/quorum`. If every standby is a quorum member, `5003`
has no eligible backend. Use `5000` for reads that must see a previous
write. See [the dual-pool examples](examples/README.md).

### cluster with connection_mode: pgcat

```
postgresql://app_user:secret@<vip-or-host>:6433/app?sslmode=disable
```

PgCat routes eligible standalone reads to replicas and writes to the
primary. Explicit transactions stay on the primary. The client protocol
uses MD5 authentication. See [PgCat configuration](docs/PGCAT.md) and
[the Python example](examples/pgcat_single_pool.py).

**Why can't HAProxy alone do this?** It operates on TCP connections, not
SQL - it cannot look inside an already-open connection mid-stream and
decide "this particular query is a SELECT, reroute it." A TCP connection
is pinned to one backend for its whole lifetime; this is a structural
limit of every L4 proxy, not a gap in configuration. PgCat solves this by
actually speaking the PostgreSQL wire protocol - see docs/PGCAT.md.

Point any of the above at the **VIP** if `keepalived_enabled: true`, or at
any individual node's address otherwise - every node has the same view of
cluster state.

### Things that will bite you if you ignore them

- **Replication lag is real**, in cluster mode. A replica can be
  milliseconds to seconds behind the primary. If your app writes something
  and immediately reads it back expecting to see it, that read must go to
  the primary (port 5000, or an explicit transaction with PgCat) - not a
  replica. This is the single most common bug in read/write-split
  applications.
- **Explicit transactions and PgCat**: once you send `BEGIN`, PgCat routes
  everything until `COMMIT` to the primary, since it can't know in advance
  whether a later statement will write. An ORM that wraps read-only work
  in an unnecessary transaction loses the replica benefit for it - see
  docs/PGCAT.md.
- **PgBouncer pools in `transaction` mode** (single_node and
  connection_mode: haproxy): the server-side connection returns to the
  pool at the end of each transaction, not each client disconnect -
  session-level features like bare `SET`, prepared statements kept open
  across transactions, `LISTEN`/`NOTIFY`, and advisory locks held outside
  a transaction can all behave unexpectedly. Use `SET LOCAL` inside the
  transaction it applies to.
- **Direct PostgreSQL connections** on `5432` can use `sslmode=require` with
  a self-signed pair generated in `/etc/postgresql-ssl` unless you set
  `pg_ssl_cert_file`/`pg_ssl_key_file`. It does not verify server identity,
  so `sslmode=verify-full` needs a real CA-issued certificate.
- **Provisioning app users/databases**: this role does not create your
  application's database or role unless you tell it to. Add entries to
  `postgres_users` and `postgres_databases` in `group_vars/all/vars.yml`
  (passwords go in the vault). PgCat builds its pools from those entries.


## Tearing everything down

`cleanup.yml` removes what this role installed. It refuses to run without a
confirmation phrase, and **by default it also deletes the live database, the
etcd data and the local pgBackRest backups - there is no undo.**

```bash
ansible-playbook cleanup.yml -e cleanup_confirm=yes-tear-it-down
# keep the data instead:
#   -e cleanup_wipe_data=false      keep the PostgreSQL and etcd data directories
#   -e cleanup_wipe_backups=false   keep the local pgBackRest repository
# only some hosts:  --limit db3
```

It stops and disables every service and timer (PgCat, HAProxy, PgBouncer,
keepalived, Patroni, PostgreSQL, etcd, exporters, backup timers), removes the
configs, units, binaries, generated SSL certificates and pgBackRest SSH keys,
closes the firewalld ports and undoes the SELinux changes (RedHat family),
removes the packages the role installed plus the PGDG repository, and drops
the `etcd`/`pgcat` users. It reads `/etc/postgres-ha-pg-version`, so it finds
the right PostgreSQL version even though `pg_version` defaults to `auto`.

Left alone on purpose, because other things on the host usually need them:
firewalld itself, chrony, EPEL/CRB, generic prerequisites (curl, tar, ...),
`psmisc`, and compiler packages installed for a PgCat source build. An
off-host pgBackRest repository (S3/Azure/GCS) is not touched either. Kernel
parameters, transparent huge pages and `ip_nonlocal_bind` keep their runtime
values until the next reboot; the files that set them at boot are removed.

## Configuration reference

Full per-component settings tables (Patroni, PostgreSQL, PgBouncer,
HAProxy, PgCat, etcd, pgBackRest, watchdog, keepalived, monitoring, host
tuning) live in [docs/CONFIGURATION.md](docs/CONFIGURATION.md), so this
file doesn't try to hold all of it. Query-level read/write splitting via
PgCat has its own deep-dive at [docs/PGCAT.md](docs/PGCAT.md).


## Before you go to production

See "Known limitations" in `roles/postgres_ha/README.md` - in particular,
**WAL archiving is enabled via pgBackRest** by default (`archive_command` configured). SSL
certificate is self-signed. Both need real configuration for a
production deployment.

## License

See `LICENSE`.
