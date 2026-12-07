# Films and the phone remote

Plays films and TV episodes from the Pi, controlled from a web page on your phone.

Each title is re-encoded once, on a faster computer, as 720×576 at 25 fps with stereo audio and its subtitle tracks kept separate. The Pi then only has to decode it. The renderer shows each frame for exactly two 50 Hz fields, using the audio as the clock.

The remote lists what's on the Pi, plays, pauses, seeks, switches audio and subtitle tracks, adjusts saturation (per film, or per series) and switches sound to [headphones](headphones.md). Series carry on to the next episode. Stopping after the first 30 s saves a resume point, except in the last two minutes.

## Needs

- [Setup](setup.md) with 576i
- On the Pi: `ffmpeg fonts-dejavu-core alsa-utils`
- A reverse proxy for the remote, set up after it's installed: see [remote access](remote-access.md)
- To prepare titles: a computer with Python 3.10+, a clone of this repo, and either Docker (the Jellyfin image is used only for its ffmpeg build) or a local ffmpeg with zscale and libx264
- About 1.5 GB per prepared feature film

## Install the remote

```sh
sudo useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin crt-control
sudo install -d -m 0755 /opt/crt-control /etc/crt-control
sudo install -m 0644 controller/crt-control.py /opt/crt-control/
sudo cp -rT controller/web /opt/crt-control/web
echo '<phone-address>' | sudo tee /etc/crt-control/peers
echo 'CRT_CONTROL_ORIGIN=<origin>' | sudo tee /etc/crt-control/origin.env
sudo install -m 0644 controller/crt-control.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now crt-control
```

`<phone-address>` is the address the proxy will see the phone as, and `<origin>` the address the phone will open. [Remote access](remote-access.md) gives both for each proxy. `peers` takes one address or CIDR range per line.

## Install the player

The player needs the `crt-control` group from the step above.

```sh
sudo groupadd --system crt-cinema
sudo useradd --system --gid crt-cinema --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin crt-cinema
sudo install -d -m 0755 /opt/crt-cinema
sudo install -d -m 0755 -o "$USER" /var/lib/crt-cinema/films
sudo install -m 0644 cinema/crt-cinema.py /opt/crt-cinema/
sudo install -m 0644 cinema/crt-cinema.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now crt-cinema
sudo systemctl restart uxplay-576i    # the renderer opens its film socket once the group exists
```

The library belongs to your login so you can copy titles into it over SSH. Try the demo titles:

```sh
python3 tools/make-demo-assets.py build/demo
cp -r build/demo/films/. /var/lib/crt-cinema/films/
```

Films go in `<Film (Year)>/` and episodes in `<Series>/<SxxEyy>/`, each folder holding the video, `crt.json` and `still.jpg`.

Sound goes to `plughw:CARD=Headphones,DEV=0`, the Pi's built-in audio, which the adapter carries to the SCART lead. Change `CRT_CINEMA_ALSA` in the unit for anything else.

## Prepare your own titles

On the other computer:

```sh
CRT_LIB=~/Videos CRT_OUT=~/Videos/CRT CRT_ENCODER=local \
  python3 cinema/crt-cinema-encode.py ~/Videos/"Example Film (1950)"      # --dry-run prints the plan without encoding
rsync -a ~/Videos/CRT/"Example Film (1950)" <pi>:/var/lib/crt-cinema/films/
```

The source has to be under `CRT_LIB`. For an episode, pass the video file with `--name "Example Series/S01E01" --series "Example Series" --season 1 --episode 1`. Leave out `CRT_ENCODER=local` to use Docker. For a library on a server, `encode-queue.sh` works through a list of folder names under `$CRT_LIB/Film/`, `encode-worker.sh` encodes on a separate machine and pushes the results back, and `sync-films.sh` copies new titles from the server to the Pi. `build-catalog.sh` can add titles, synopses and posters from a Jellyfin server to the remote.

What the encoder does:

| | |
|---|---|
| Picture | Removes baked-in letterbox bars, then scales into the 640×544 picture area with BT.601 pixel aspect. `--frame full` uses the full width instead. PAL 4:3 SD sources pass through. |
| Frame rate | 23.976 fps becomes 25 fps (the PAL speed-up, with pitch-corrected audio). 30 and 60 fps sources drop frames. |
| HDR | Tone-mapped to SDR |
| Audio | The first non-commentary track per language, downmixed to stereo and loudness-normalised. `CRT_AUDIO_ORDER=jpn,eng` sets the order. |
| Subtitles | Up to three tracks in `CRT_SUB_LANGS` (default `eng`). Bitmap subtitles are scaled into the bar under the picture; text subtitles are restyled in DejaVu Sans. |
| Video | H.264 at CRF 16 with `--tune animation` by default. Use `--tune film` for live action. |

On a 4-core Pentium 8505, 1080p HEVC sources prepared at about 2.4× real time and 4K HDR at about 0.9×.

## Check

Open the remote. Ready lists the titles on the Pi.

```sh
journalctl -u uxplay-576i -u crt-cinema -f
# Playing Demo Film (2026) from 0.0s (audio 0, subtitles -1)
# CRT Cinema frames on screen
# CRT Cinema: session ended (...); <frames> frames, <n> held longer than two fields
```

"Held longer than two fields" should be close to zero apart from pauses. On the TV, check that pans move evenly, subtitles sit inside the picture and speech is in sync. If speech is early or late, adjust `CRT_CINEMA_AV_OFFSET` (default 0.05 s).

## Troubleshooting

| Symptom | Fix |
|---|---|
| Remote shows "Can't reach the CRT Pi" | `crt-cinema` isn't running, or the proxy isn't forwarding to the socket |
| 403 "approved device" | The phone's address isn't in `peers`. On a LAN, give the phone a fixed DHCP address. |
| "Request must come from CRT Control" | `CRT_CONTROL_ORIGIN` must match the scheme, host and port the phone uses |
| Renderer log: `CRT Cinema input unavailable` | Create the `crt-cinema` group and restart `uxplay-576i` |
| A title is missing | Its folder needs a `crt.json` naming a video file in the same folder. Folders starting with `.` are ignored. |
| No sound | Pause and resume, which restarts `aplay` |
| Subtitles the wrong size | `CRT_CINEMA_SUB_SCALE` (default 1.3) |
| Stutter | `vcgencmd get_throttled` and the CPU temperature. Decode runs at about 2.5× the speed needed on a Pi 4. |
