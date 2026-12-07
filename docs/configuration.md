# Configuration

Settings are environment variables. The renderer reads `/etc/crt-video/crt-video.env`, the remote reads `/etc/crt-control/origin.env`, and the player is configured with systemd drop-ins in `/etc/systemd/system/crt-cinema.service.d/` (see `cinema/examples/`).

## Renderer

| Variable | Default | |
|---|---|---|
| `CRT_USER` | (required) | Account that runs UxPlay |
| `CRT_VC4_SRCVERSION` | (required) | `srcversion` of the rebuilt `vc4.ko`; the renderer won't start with any other module |
| `CRT_AIRPLAY` | `1` | `0` runs without UxPlay |
| `CRT_AIRPLAY_NAME` | `CRT` | AirPlay receiver name (the progressive receiver sets `-n` in its unit instead) |
| `CRT_UXPLAY` | `/usr/local/bin/uxplay` | UxPlay binary |
| `CRT_SLIDES` | `/var/lib/crt-576i/slides` | Slideshow folder |
| `CRT_FFMPEG` | `/usr/bin/ffmpeg` | Used to decode slides |

`crt-mode` reads `CRT_MODE_FILE` (default `/boot/firmware/crt-mode.txt`) from its own environment, not from this file.

## Remote

| Variable | Default | |
|---|---|---|
| `CRT_CONTROL_ORIGIN` | (required) | The page's address as the phone sees it, e.g. `https://crt.example.net:11443` |
| `CRT_CONTROL_PEERS` | `/etc/crt-control/peers` | Allowed client addresses or CIDR ranges, one per line |
| `CRT_CONTROL_RUN` | `/run/crt-control` | Folder for the socket |
| `CRT_CONTROL_SOCKET_GROUP` | | Let this group's proxy connect (socket mode 0660 instead of 0600) |
| `CRT_CONTROL_WEB` | `web/` next to the script | The page's files |
| `CRT_CINEMA_CONTROL` | `/run/crt-cinema/control.sock` | The player's socket |
| `CRT_CINEMA_LIBRARY` | `/var/lib/crt-cinema/films` | Prepared titles, for stills and the catalogue |

## Player

| Variable | Default | |
|---|---|---|
| `CRT_CINEMA_LIBRARY` | `/var/lib/crt-cinema/films` | Prepared titles on the Pi |
| `CRT_CINEMA_ALSA` | `plughw:CARD=Headphones,DEV=0` (set in the unit) | ALSA output for the TV. `Headphones` is the Pi's built-in audio, not Bluetooth. |
| `CRT_CINEMA_AV_OFFSET` | `0.05` | Seconds to shift sound against picture |
| `CRT_CINEMA_SUB_SCALE` | `1.3` | Bitmap subtitle scale |
| `CRT_CINEMA_STATE` | `/var/lib/crt-cinema/state/state.json` | Resume points, tracks and settings |
| `CRT_CINEMA_CONTROL` | `/run/crt-cinema/control.sock` | Control socket |
| `CRT_CINEMA_CONTROL_GROUP` | `crt-control` | Group allowed to use the control socket |
| `CRT_CINEMA_VIDEO` | `/run/crt-film/video.sock` | The renderer's film socket |
| `CRT_CINEMA_WORK` | `/run/crt-cinema` | Scratch folder for subtitle and direct-play links |
| `CRT_CINEMA_NETWORK_LIBRARY` | | Mounted [network library](network-library.md) |
| `CRT_CINEMA_NETWORK_NAME` | `the media server` | How messages refer to it |
| `CRT_CINEMA_DIRECT_FILE` | | One unprepared file for [direct play](network-library.md#direct-play-experimental) |
| `CRT_CINEMA_DIRECT_TITLE` | the file name | Its title in the remote |
| `CRT_CINEMA_DIRECT_LANGUAGE` | `und` | Its audio language |
| `CRT_CINEMA_DIRECT_SUBTITLES` | | `1` if its first subtitle stream is text |
| `CRT_CINEMA_DIRECT_SPEED` | `1.0427` (25/23.976) | Its speed-up |
| `CRT_CINEMA_BT_ADDRESS` | | [Headphones](headphones.md) address; empty turns them off |
| `CRT_CINEMA_BT_NAME` | `Headphones` | Their name in the remote |
| `CRT_CINEMA_BT_LATENCY` | `0.20` | Extra audio delay in seconds for the headphones |

## Encoder

These run on the computer that prepares titles.

| Variable | Default | |
|---|---|---|
| `CRT_LIB` | `/srv/media/videos` | Source library |
| `CRT_OUT` | `/srv/media/videos/CRT` | Where prepared titles go |
| `CRT_ENCODER` | `docker` | `docker` (Jellyfin image's ffmpeg) or `local` |
| `CRT_FFMPEG_IMAGE` | `jellyfin/jellyfin:latest` | Image for `docker` |
| `CRT_CPUS`, `CRT_THREADS` | `4` | CPU limit and encoder threads |
| `CRT_AUDIO_ORDER` | | Preferred audio languages, e.g. `jpn,eng` |
| `CRT_SUB_LANGS` | `eng` | Subtitle languages to keep |

The optional server scripts in `cinema/` (`encode-queue.sh`, `encode-worker.sh`, `sync-films.sh`, `build-catalog.sh`) list their own settings and defaults at the top of each file.
