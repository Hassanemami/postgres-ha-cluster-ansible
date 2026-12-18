# Application connection examples

Choose the example that matches the [deployment mode](../README.md#connecting-your-application).
The Python and Node.js files export functions. Import them from an application
or a test shell after creating the database, user and table.

| Example | Driver | Routing |
|---|---|---|
| [python_sqlalchemy.py](python_sqlalchemy.py) | SQLAlchemy and psycopg2 | HAProxy writes on `5000`, reads on `5001` |
| [node_pg.js](node_pg.js) | Node.js `pg` | Two HAProxy pools with the same ports |
| [pgcat_single_pool.py](pgcat_single_pool.py) | SQLAlchemy and psycopg2 | One PgCat pool on `6433` |
| [libpq_target_session_attrs.md](libpq_target_session_attrs.md) | libpq | Direct connections to PostgreSQL on `5432` |

## Prepare a test database

For a cluster, set `DB_HOST` to the [Keepalived VIP](../docs/keepalived.md)
when enabled, or to a node address. For a single node, use its address
and connect directly on `5432` or through PgBouncer on `6432`.
Allow the client CIDR in `pg_hba_extra_networks` for direct remote access.
Set `DB_NAME`, `DB_USER` and
`DB_PASSWORD` through your environment or secret manager. The sample names
are `app` and `app_user`. For PgCat, declare the database and user in
`postgres_databases` and `postgres_users` before deployment.

In a disposable database, run this as the application role on the primary.

```sql
CREATE TABLE orders (id integer PRIMARY KEY, amount numeric(12, 2) NOT NULL);
```

## Choose the transport

The Python examples default to `PGSSLMODE=require`. The Node.js example
checks the server certificate unless you explicitly select `disable`.
The supplied PgBouncer and PgCat listeners do not terminate TLS. HAProxy
forwards TCP to PgBouncer. Configure TLS on your client endpoint before
using an untrusted network. For an isolated lab with the supplied listeners,
set `PGSSLMODE=disable` in the test shell only. This sends traffic in plaintext.

## Run a smoke test

From this directory, install the driver for the example you want. Use a
fresh order ID each time.

```bash
python3 -m pip install sqlalchemy psycopg2-binary
python3 - <<'PY'
import python_sqlalchemy as db
# For PgCat, replace the import with: import pgcat_single_pool as db
db.create_order(101, 12.50)
print(db.get_order_after_write(101))
print(db.list_recent_orders())
PY
```

For Node.js, install `pg` with `npm install pg` and import `./node_pg.js`.
Call `createOrder`, `getOrderAfterWrite` and `listRecentOrders` in that order.

## Check routing

Run `SELECT pg_is_in_recovery();` through each endpoint. HAProxy port
`5000` should return false. Ports `5001`, `5002` and `5003` should return
true when an eligible standby exists. Port `5003` can have no backend
when all standbys are quorum members.

PgCat can send standalone reads to replicas. The Python example uses
autocommit for the list query and an explicit transaction for the
read immediately after a write. Replication lag can affect the list.

## Check writes after a VIP move

Open a new connection to the same VIP on port `5000` for HAProxy or
`6433` for PgCat. Use an application role with permission to create
temporary tables. Run this transaction before and after the move.

```sql
BEGIN;
CREATE TEMP TABLE routing_check (id integer);
INSERT INTO routing_check VALUES (1);
SELECT pg_is_in_recovery(), count(*) FROM routing_check;
ROLLBACK;
```

Expect `false` and one row counted. The rollback removes the temporary
table. Existing TCP sessions can break during a move, so the application
must be able to reconnect.
