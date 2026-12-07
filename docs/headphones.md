# Headphones

Switches a film's sound between the TV and Bluetooth headphones from the remote, keeping the picture in sync.

## Needs

- [Films](films.md)
- Headphones that support A2DP
- `bluez` and BlueALSA (`bluez-alsa-utils`), with the `bluealsa` service running

## Install

Put the headphones in pairing mode, find their address, and pair them once:

```sh
bluetoothctl --timeout 20 scan on
bluetoothctl devices
bluetoothctl --agent NoInputNoOutput --timeout 22 pair 00:11:22:33:44:55
bluetoothctl trust 00:11:22:33:44:55
bluetoothctl info 00:11:22:33:44:55 | grep Bonded    # must be yes
```

Then add the drop-in and set the address and name:

```sh
sudo install -D -m 0644 cinema/examples/bluetooth.conf /etc/systemd/system/crt-cinema.service.d/bluetooth.conf
sudoedit /etc/systemd/system/crt-cinema.service.d/bluetooth.conf
sudo systemctl daemon-reload && sudo systemctl restart crt-cinema
```

## Use

During playback, choose the headphones under Sound in the remote. If they're bonded but not connected, the button reads Connect headphones and asks BlueZ to connect them. It never scans or pairs. Switching in either direction restarts playback at the same position. If the headphones go away, the next film plays on the TV.

## Check

`bluealsa-aplay -L` lists the headphones with `PROFILE=a2dp`, and the remote shows them as an output.

Watch someone speak in close-up. If the sound is late, raise `CRT_CINEMA_BT_LATENCY` (default 0.20 s). If it's early, lower it. The right value depends on the headphones and codec.

## Troubleshooting

| Symptom | Fix |
|---|---|
| "Could not connect" | Turn the headphones on, and disconnect them from any other device first |
| "not paired with the Pi" | Pair again and check `Bonded: yes` |
| Headphones never appear | Check `CRT_CINEMA_BT_ADDRESS`, that `bluealsa` is running and that `bluealsa-aplay -L` lists them. The player looks every 5 s. |
