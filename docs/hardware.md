# Hardware

## Reference build

| Part | Model | Notes |
|---|---|---|
| TV | Sony KV-14T1U | 14" Trinitron, UK model, RGB SCART, PAL |
| Pi | Raspberry Pi 4 Model B | Raspberry Pi OS Lite 64-bit (Bookworm), kernel `6.12.x+rpt-rpi-v8` |
| Earlier Pi | Raspberry Pi 3 Model B Rev 1.2 | Raspberry Pi OS Lite 64-bit (Trixie). Progressive modes only. |
| Adapter | OSA Electronics RGBerry SCART, Rev. A1 | GPIO DPI to RGB SCART, with a fully wired male-to-male SCART lead |
| Audio | The adapter's SCART audio | PWM on GPIO 18/19 |
| Headphones | Sony WH-1000XM5 | A2DP, SBC, via BlueALSA |

The presets in `display/presets/` wire the adapter like this:

- RGB666 on GPIO 0–9, 12–17, 20–25 (`rgb666-padhi`)
- HSYNC/VSYNC on GPIO 3/2, inverted. I2C must be off (`dtparam=i2c_arm=off`).
- Audio on GPIO 18/19 (`dtoverlay=audremap,pins_18_19`)

Use a full-spec power supply. `vcgencmd get_throttled` should read `0x0`.

## Modes

| Mode | Timing | Pi 3 | Pi 4 | Reference TV |
|---|---|---|---|---|
| `osa-240p` | 9.6 MHz, 16.30 kHz, 61.27 Hz | Tested | Not tried | Broke up |
| `240p` | 900×240, 15.625 kHz, 58.74 Hz | Tested | Not tried | Stable |
| `pal-288p` | 1350×288, 15.625 kHz, 50.08 Hz | Tested | Boot mode only | Stable on the Pi 3 |
| 576i | 13.5 MHz, H 720/732/795/864, V 576/580/586/625, -hsync -vsync | Not tried | Tested | Stable with the flicker filter |

If a mode breaks up, try another SCART lead before another preset. Early tests here broke up, including a third-party CRT image through the same adapter and lead, and later tests were stable. The cause wasn't confirmed, and `osa-240p` wasn't retried after that.

## Other setups

The TV has to accept RGB on SCART. Many sets only take composite, or only take RGB on one socket. All the working modes use a 15.625 kHz line rate, so a PAL set is the best bet. 60 Hz-like modes vary by set: the KV-14T1U was stable at 58.74 Hz. There's no NTSC preset.

The picture area (see [setup](setup.md#picture-area-and-flicker-filter)) and the padding in `airplay/85-scart-288p.conf` were fitted to the reference TV's overscan. Measure yours with `crt-test overscan`.

Other DPI-based RGB adapters should work the same way, but their pin mapping, sync polarity and audio pins may differ. Those settings are in `display/presets/*.txt`.

The Pi 3 is probably too slow for software H.264 decode of films and AirPlay at 576i. The Pi 400 has the same SoC as the Pi 4 but is untested. On the Pi 5, DPI goes through RP1, so the VC4 module change doesn't apply.

If the adapter has no audio, see `CRT_CINEMA_ALSA` in [configuration](configuration.md). For AirPlay, edit `-as` in `renderer/mirror-576i.py` (then `sudo make install` in `renderer/`) or in `85-scart-288p.conf`.

## What has been verified

| Feature | Without a TV (test suite, or on the Pi) | On the reference TV |
|---|---|---|
| Progressive modes | Presets and test patterns | Pi 3: 1350×288 and 900×240 stable |
| 576i | Flicker filter; preflight on the Pi 4; vblank every 20.000 ms | Stable, with the flicker filter |
| AirPlay | | 576i on the Pi 4; progressive at 450×240 and 900×240 on the Pi 3 |
| Slideshow | Decode, crossfade and dimming | Runs as the idle screen |
| Remote | Access control and command validation | Used from an iPhone behind Tailscale Serve |
| Prepared films | Player and frame pacing; on the Pi 4, 729/729 frames held two fields and A/V within about 30 ms | A feature film: picture, bitmap subtitles, audio track switching and lip sync. 3,433 frames held two fields apart from a pause. |
| Network library | On the Pi 4: playback, seeking, and local playback during an outage | One network-only clip |
| Direct play (experimental) | Start part-way with subtitles | One SD episode |
| Headphones | Pairing, and reconnecting after a power cycle | Lip sync on one episode, one pair of headphones |

Not tested: the LAN setup with Caddy, and these install steps on a freshly flashed Pi.

Not measured: 576i field order on a scope or capture device, and whether the adapter drives SCART pin 16 (RGB switching).
