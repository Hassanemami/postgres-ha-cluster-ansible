# Keepalived (floating VIP)

Keepalived is optional and disabled by default. Reserve a free IPv4
address on the nodes' shared subnet outside the DHCP pool. Allow unicast
VRRP (IP protocol 112) between all peers. Set a unique
`vault_keepalived_auth_pass` of up to eight characters in the encrypted vault.

```yaml
keepalived_enabled: true
keepalived_vip: "10.0.0.10"
```

Each node checks its local TCP listener every two seconds, using the HAProxy
write port or the PgCat port. After two failed checks the owner releases the
VIP. A recovering node waits for two successes. With `nopreempt`, recovery
does not force another move. The listener check does not verify database
queries. Clients must reconnect after a move.

Check `ip -4 addr show` on all nodes. Exactly one should hold the VIP.
In a test environment, stop the proxy on that node, verify that the address
moves and a new connection can write through it, then restart the proxy.
