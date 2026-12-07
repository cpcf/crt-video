# Remote access

The phone remote ([films](films.md)) listens only on `/run/crt-control/control.sock`. Install it first, then put a reverse proxy in front. The proxy must:

- forward to a Unix socket
- set `X-Forwarded-For` to the phone's address, once, replacing anything the client sent
- serve on the exact origin you put in `CRT_CONTROL_ORIGIN`

After changing `/etc/crt-control/peers` or `origin.env`, run `sudo systemctl restart crt-control`.

## Tailscale Serve (tested)

Serve gives HTTPS with a valid certificate, reachable only from devices on your tailnet.

```sh
sudo tailscale serve --bg --https=11443 unix:/run/crt-control/control.sock
tailscale serve status
```

Flags vary between Tailscale releases; check `tailscale serve --help`. Then:

- `CRT_CONTROL_ORIGIN=https://<pi-name>.<your-tailnet>.ts.net:11443`
- `/etc/crt-control/peers`: Tailscale addresses (`tailscale ip`) of allowed devices

Serve runs as root, so the default 0600 socket mode works. Funnel requests are refused.

Disable with `sudo tailscale serve --https=11443 off`. Avoid `tailscale serve reset`; it clears every Serve configuration on the machine.

## LAN with Caddy (untested)

The controller supports this, but the setup hasn't been run end to end.

Give Caddy group access to the socket:

```sh
sudo mkdir -p /etc/systemd/system/crt-control.service.d
sudo tee /etc/systemd/system/crt-control.service.d/caddy.conf <<'EOF'
[Service]
SupplementaryGroups=caddy
Environment=CRT_CONTROL_SOCKET_GROUP=caddy
EOF
sudo systemctl daemon-reload && sudo systemctl restart crt-control
```

Caddyfile, plain HTTP:

```
:8080 {
	reverse_proxy unix//run/crt-control/control.sock
}
```

Caddy sets `X-Forwarded-For` from the connection and ignores client-supplied values unless trusted proxies are configured. Then:

- `CRT_CONTROL_ORIGIN=http://<pi-address>:8080`
- `/etc/crt-control/peers`: the phone's LAN address or a range such as `192.0.2.0/24`

Over plain HTTP, anyone on the network with an allowed address can control the TV. For HTTPS, use Caddy's internal CA and install its root certificate on the phone.

