# AirPlay

Screen mirroring from a Mac or iPhone, using [UxPlay](https://github.com/FDH2/UxPlay).

There are two receivers:

- The 576i renderer runs UxPlay itself, then insets, filters and shows the frames alongside films and the slideshow.
- `airplay/uxplay-crt` runs UxPlay straight to the DPI output in the progressive boot mode, with a dim clock on the console when idle. It doesn't need the rebuilt module.

## Needs

- [Setup](setup.md)
- UxPlay 1.73 or later, built from source following its README and installed at `/usr/local/bin/uxplay` (1.73.7 is tested)
- `avahi-daemon figlet gstreamer1.0-libav gstreamer1.0-alsa`
- The Mac or iPhone on the same subnet, with mDNS not blocked

## Install

Progressive receiver:

```sh
sudo install -m 0755 airplay/uxplay-crt airplay/crt-idle /usr/local/bin/
sudo install -m 0644 airplay/uxplay-scart.service /etc/systemd/system/uxplay.service
sudo install -D -m 0644 airplay/85-scart-288p.conf /etc/systemd/system/uxplay.service.d/85-scart-288p.conf
sudo install -m 0644 airplay/crt-idle.service /etc/systemd/system/
sudo systemctl disable getty@tty1
sudo systemctl daemon-reload && sudo systemctl enable --now crt-idle
```

Without the 576i renderer, also run `sudo systemctl enable --now uxplay`. With it, leave `uxplay.service` disabled; the renderer starts it as a fallback if 576i fails, so install it either way.

`85-scart-288p.conf` scales the picture for `pal-288p` and the reference TV's overscan. With another boot mode, change its scale, padding and output size.

576i renderer:

```sh
sudoedit /etc/crt-video/crt-video.env    # CRT_AIRPLAY=1
sudo systemctl restart uxplay-576i       # the TV re-syncs on every restart
```

The receiver is called CRT. `CRT_AIRPLAY_NAME` changes it for the 576i renderer; for the progressive receiver, edit `-n` in `85-scart-288p.conf`.

## Check

Mirror from Control Centre, Screen Mirroring.

```sh
journalctl -u uxplay-576i -f
# Receiver started: CRT
# AirPlay: 1 filtered frames sent to local scanout
```

On the TV, the desktop should fill the picture without clipping, and scrolling shouldn't tear.

## Troubleshooting

| Symptom | Fix |
|---|---|
| Receiver not listed | `avahi-daemon` running and both devices on the same subnet. Guest and mesh networks can block mDNS. |
| Last frame stays after disconnecting (progressive) | `uxplay-crt` restarts UxPlay on disconnect to clear it; check the unit runs the wrapper |
| UxPlay exits at startup | `kmssink` needs a connected display; `uxplay-crt` waits for one |
| Stutter over Wi-Fi | Use Ethernet. A direct cable to the Mac with a link-local-only NetworkManager profile works. |
