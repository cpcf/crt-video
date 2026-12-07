# Setup

Gets a picture from the Pi's DPI pins through the SCART adapter, then switches it to 576i with the renderer. Every feature needs this.

The stock kernel gives a progressive 288p mode, which is enough for AirPlay and for testing the adapter, lead and TV. The slideshow and films need 576i, which needs a rebuilt `vc4` module.

## Needs

- Raspberry Pi OS Lite 64-bit, Bookworm (the version tested on the Pi 4), with SSH enabled
- This repo cloned on the Pi. Commands below run from its root.
- `sudo apt install git build-essential python3 libdrm-tests gstreamer1.0-tools gstreamer1.0-plugins-base gstreamer1.0-plugins-good gstreamer1.0-plugins-bad`

## Progressive 288p

```sh
sudo useradd --create-home --groups video,render,audio crt
sudo install -m 0755 display/crt-mode display/crt-test /usr/local/bin/
sudo install -d /usr/local/share/crt-video/presets
sudo install -m 0644 display/presets/*.txt /usr/local/share/crt-video/presets/
sudo cp /boot/firmware/config.txt /boot/firmware/config.txt.pre-crt
printf '[all]\ninclude crt-mode.txt\n' | sudo tee -a /boot/firmware/config.txt
sudo crt-mode pal-288p
```

`crt-mode` writes `/boot/firmware/crt-mode.txt` from a preset in `display/presets/`. Power off and unplug the Pi, fit the adapter, connect it to the TV's RGB SCART input and boot.

```sh
cat /sys/class/drm/card*-DPI-1/status    # connected
cat /sys/class/drm/card*-DPI-1/modes     # 1350x288
sudo crt-test grid --seconds 60          # also: overscan, bars, black-level
```

On the TV, the grid should be steady with no rolling, tearing or colour fringing.

The overscan pattern draws outlines at 0% (white), 2% (red), 5% (green) and 10% (blue) in from each edge. Note which ones are visible: the picture area should sit inside them.

If the TV rejects 50 Hz, `crt-mode 240p` may still work for progressive AirPlay, but 576i is also 50 Hz. The 576i renderer starts from `pal-288p` or `240p`, not `osa-240p`.

## 576i

Build the patched module, check it against the running kernel, then install it as an override ([more detail](../display/vc4-interlace/README.md)):

```sh
bash display/vc4-interlace/build-module        # needs about 1.5 GB free
bash display/vc4-interlace/check-module ~/vc4-build/vc4.ko
sudo install -D -m 0644 ~/vc4-build/vc4.ko /lib/modules/$(uname -r)/updates/crt-576i/vc4.ko
sudo depmod && sudo reboot
```

After the reboot, this should print the `srcversion` that `check-module` printed:

```sh
cat /sys/module/vc4/srcversion
```

Install the renderer, putting that value in `CRT_VC4_SRCVERSION`:

```sh
cd renderer && make && sudo make install && cd ..
sudo install -d /etc/crt-video
sudo install -m 0644 config/crt-video.env.example /etc/crt-video/crt-video.env
sudoedit /etc/crt-video/crt-video.env
sudo install -m 0644 renderer/uxplay-576i.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now uxplay-576i
```

The renderer switches to 576i, shows 60 frames of colour bars to check that page flips land on vblank, and restores the boot mode when it stops. With AirPlay off and no slides installed, the bars stay on screen:

```sh
journalctl -u uxplay-576i -b | grep -E 'Preflight|Started|restored'
# Preflight passed: 60 confirmed vblank flips; framebuffer N active
# Started without AirPlay
```

`Slide Projector unavailable` and `CRT Cinema input unavailable` are expected until the slideshow and films are installed.

If the renderer can't start, for example after a kernel update, systemd starts the progressive AirPlay receiver instead, if it's installed (see [AirPlay](airplay.md)).

## Picture area and flicker filter

AirPlay and films are inset into 640×544 at (38, 14) in the 720×576 frame, which suited the reference TV's overscan. Slides are shown full-frame, so they carry their own border. To change the area, edit the `pipe` string in `renderer/mirror-576i.py` (then `cd renderer && sudo make install && sudo systemctl restart uxplay-576i`), `SAFE` in `cinema/crt-cinema-encode.py` and `tools/make-demo-assets.py`, and `SAFE_BOTTOM`/`CENTRE_X` in `cinema/crt-cinema.py`. Direct play uses its own area in `direct_cmd`.

Single-pixel horizontal lines flicker at 25 Hz in 576i, so the renderer blurs each frame vertically by `[1, 2, 1]/4` (`renderer/filter-576i.c`). It was chosen by eye on the reference TV.

## Troubleshooting

| Symptom | Check |
|---|---|
| Rolling, tearing or colour bands | The SCART lead first, then the TV input, then another preset |
| Connected, but nothing on the TV | Adapter seated; `dtparam=i2c_arm=off` present; nothing later in `config.txt` uses GPIO 2/3 |
| `crt-test`: "Expected one connected DPI output" | Check the boot preset with `crt-mode status` (`hdmi` means it isn't on SCART), then reboot |
| Renderer exits: patched VC4 not available | The kernel was updated. Rebuild the module and update `CRT_VC4_SRCVERSION`. |
| Renderer exits with an `AssertionError` at start | The boot mode isn't `pal-288p` or `240p` |
| Preflight under 60 flips | `journalctl -k` for VC4 errors |
