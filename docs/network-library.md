# Network library

Plays prepared titles from an SMB share, so they don't all need copying to the Pi. When a title is in both places, the server's copy plays. When the server is off, local titles still play and server-only ones show as unavailable. A hung mount doesn't block the remote or local playback. Server-only titles have no still image in the remote.

## Needs

- [Films](films.md) working with local titles
- A read-only SMB 3 share of the prepared folder (the encoder's `CRT_OUT`)
- `cifs-utils` on the Pi, and a reliable connection to the server. Wired is best.

## Install

Edit `What=` in the mount unit to point at your server and share, then:

```sh
sudo apt install cifs-utils
sudo install -d /var/lib/crt-cinema/network
sudo install -m 0644 'cinema/examples/var-lib-crt\x2dcinema-network.mount' \
  'cinema/examples/var-lib-crt\x2dcinema-network.automount' /etc/systemd/system/
sudo install -D -m 0644 cinema/examples/network-library.conf /etc/systemd/system/crt-cinema.service.d/network-library.conf
sudo systemctl daemon-reload
sudo systemctl enable --now 'var-lib-crt\x2dcinema-network.automount'
sudo systemctl restart crt-cinema
```

The example mount uses guest access. For a share with a password, use a dedicated read-only account and a root-only `credentials=` file. Share only the prepared folder, not your whole library.

## Check

Titles from the server appear in the remote within about 5 s. To see the library's state and where each title comes from:

```sh
sudo apt install socat
printf '{"cmd":"status"}\n' | sudo socat - UNIX-CONNECT:/run/crt-cinema/control.sock |
  python3 -c 'import json,sys; d=json.load(sys.stdin); print(d["network"]); [print(f["source"], f["id"]) for f in d["films"]]'
```

## Direct play (experimental)

`cinema/examples/direct-play.conf` adds one original, unprepared file to the library: a 4:3 standard-definition 23.976 fps source, such as a DVD episode. The Pi scales it, sets the pixel aspect and speeds it up to 25 fps in real time. It's listed alongside the network library, so that has to be set up first.

```sh
sudo install -D -m 0644 cinema/examples/direct-play.conf /etc/systemd/system/crt-cinema.service.d/direct-play.conf
sudoedit /etc/systemd/system/crt-cinema.service.d/direct-play.conf    # CRT_CINEMA_DIRECT_FILE and title
sudo systemctl daemon-reload && sudo systemctl restart crt-cinema
```

The file has to be somewhere the service can read, such as a second read-only automount.

This has been tried with one SD episode, on the TV and headless. Other files, frame rates and aspect ratios, more than one entry, and long-running sync haven't been tested.

## Troubleshooting

| Symptom | Fix |
|---|---|
| Titles vanish after files are moved on the server (`ESTALE`) | `sudo systemctl restart 'var-lib-crt\x2dcinema-network.mount'` while nothing is playing |
| Library stays offline after the server comes back | Automatic SMB reconnection can take more than a minute. Restart the mount as above. |
| `"network": "offline"` with the server up | Check `ls /var/lib/crt-cinema/network` works as root, the share has a folder with `crt.json`, and `journalctl -u 'var-lib-crt\x2dcinema-network.mount'` |
| Playback stops with "stalled" | Nothing arrived for 7 s. Check the network path. |
