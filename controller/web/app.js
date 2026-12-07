"use strict";
// CRT Video: the CRT Pi's phone remote. Browse the optional catalogue (/api/catalog), play what has
// been prepared for the CRT (/api/cinema).

const $ = selector => document.querySelector(selector);
const LANGUAGES = { jpn: "Japanese", eng: "English", fre: "French", fra: "French", ger: "German", deu: "German", ita: "Italian", spa: "Spanish", kor: "Korean", chi: "Chinese", und: "Unknown" };
const ICONS = {
  play: '<svg class="solid" viewBox="0 0 24 24"><path d="M8 5.2v13.6L18.8 12z"/></svg>',
  pause: '<svg class="solid" viewBox="0 0 24 24"><path d="M6.5 5h4v14h-4zM13.5 5h4v14h-4z"/></svg>',
  tv: '<svg viewBox="0 0 24 24"><rect x="3" y="5" width="18" height="12.5" rx="2.5"/><path d="M9 20.5h6"/></svg>',
  phones: '<svg viewBox="0 0 24 24"><path d="M4.5 15.5V12a7.5 7.5 0 0 1 15 0v3.5"/><rect x="3.5" y="14" width="4.5" height="6.5" rx="1.6" fill="currentColor"/><rect x="16" y="14" width="4.5" height="6.5" rx="1.6" fill="currentColor"/></svg>',
};

let catalog = [];          // catalogue titles: {kind, title, year, folder, art, overview, ...}
let cinema = null;         // /api/cinema status: {current, films, outputs, output}
let titles = [];           // joined view used for rendering
let scope = localStorage.getItem("crt-scope") === "all" ? "all" : "crt";
let tab = "all";
let busy = false;
let pollTimer;
let openTitle = null;      // title key shown in the box sheet

// --- helpers -----------------------------------------------------------------

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value == null || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "html") node.innerHTML = value;           // only ever our own ICONS
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  node.append(...children.flat().filter(c => c != null && c !== false));
  return node;
}

function clock(seconds) {
  const s = Math.max(0, Math.floor(seconds ?? 0));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}` : `${m}:${String(r).padStart(2, "0")}`;
}
function minutes(seconds) {
  const m = Math.round(seconds / 60);
  return m >= 60 ? `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, "0")} min` : `${m} min`;
}
const code = ep => `S${String(ep.season ?? 0).padStart(2, "0")}E${String(ep.episode ?? 0).padStart(2, "0")}`;
const sortKey = title => title.replace(/^(the|a|an) /i, "").toLowerCase();

function art(title, extra = "") {
  const box = el("span", { class: `art ${extra}`.trim() });
  const src = title.art ? `/art/${title.art}.jpg` : title.still ? `/cinema/still/${encodeURIComponent(title.still)}` : null;
  if (!title.art && title.still) box.classList.add("still");
  const initial = el("span", { class: "initial", "aria-hidden": "true" }, sortKey(title.title).charAt(0).toUpperCase());
  if (src) {
    const img = el("img", { src, alt: "", loading: "lazy", decoding: "async" });
    img.addEventListener("error", () => { img.remove(); box.append(initial); }, { once: true });
    box.append(img);
  } else box.append(initial);
  return box;
}

// --- data --------------------------------------------------------------------

async function api(path, options = {}) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 10000);
  try {
    const response = await fetch(path, {
      ...options, cache: "no-store", mode: "same-origin", signal: controller.signal,
      headers: { Accept: "application/json", ...(options.body ? { "Content-Type": "application/json" } : {}) },
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok && !(path === "/api/cinema" && Array.isArray(data?.films))) {
      throw new Error(data?.error ?? "Request failed");
    }
    return data;
  } finally {
    clearTimeout(timeout);
  }
}

// Join catalogue titles with what is on the CRT. Films match on their folder ("Title (Year)"),
// series on the series folder name. Items with no catalogue entry (test clips) still appear.
function join() {
  const films = cinema?.films ?? [];
  const byFolder = new Map(catalog.map(item => [item.folder.toLowerCase(), item]));
  const joined = new Map();
  for (const item of catalog) joined.set(item.folder.toLowerCase(), { ...item, key: item.folder.toLowerCase(), crt: null });
  for (const film of films) {
    const folder = (film.series ?? film.id).toLowerCase();
    let title = joined.get(folder);
    if (!title) {
      title = { key: folder, kind: film.series ? "series" : "film", title: film.series ?? film.title, year: film.series ? null : film.year, still: film.id, crt: null };
      joined.set(folder, title);
    }
    if (!byFolder.has(folder) && !title.still) title.still = film.id;
    if (film.series) {
      title.crt ??= [];
      title.crt.push(film);
    } else title.crt = film;
  }
  for (const title of joined.values()) {
    if (Array.isArray(title.crt)) title.crt.sort((a, b) => (a.season - b.season) || (a.episode - b.episode));
    if (!title.still && title.crt) title.still = Array.isArray(title.crt) ? title.crt[0].id : title.crt.id;
  }
  titles = [...joined.values()].sort((a, b) => sortKey(a.title).localeCompare(sortKey(b.title)));
}

function playingKey() {
  const id = cinema?.current?.film;
  if (!id) return null;
  const film = cinema.films.find(f => f.id === id);
  return (film?.series ?? id).toLowerCase();
}

// What "Resume" means for a title: a film's saved position, or the series episode to watch next.
function resumeTarget(title) {
  if (!playable(title)) return null;
  if (!Array.isArray(title.crt)) return { film: title.crt, position: title.crt.resume ?? 0 };
  const eps = title.crt.filter(e => e.available !== false);
  const watched = eps.filter(e => e.last).sort((a, b) => b.last - a.last)[0] ?? eps.find(e => e.resume);
  if (!watched) return { film: eps[0], position: 0 };
  if (watched.resume) return { film: watched, position: watched.resume };
  const next = eps[eps.indexOf(watched) + 1];
  return next ? { film: next, position: next.resume ?? 0 } : { film: watched, position: 0, again: true };
}

// --- rendering ---------------------------------------------------------------

function playable(t) { return Boolean(t.crt && [t.crt].flat().some(f => f.available !== false)); }

function renderCounts() {
  $("#count-crt").textContent = titles.filter(playable).length;
  $("#count-all").textContent = titles.length;
  for (const button of document.querySelectorAll("[data-scope]")) button.setAttribute("aria-pressed", String(button.dataset.scope === scope));
}

function renderCounter() {
  const recent = titles
    .filter(playable)
    .map(t => ({ t, last: Math.max(...[t.crt].flat().map(f => f.last ?? 0)), anyResume: [t.crt].flat().some(f => f.resume) }))
    .filter(x => x.last || x.anyResume)
    .sort((a, b) => b.last - a.last)
    .slice(0, 3);
  $("#counter").hidden = recent.length === 0;
  $("#slips").replaceChildren(...recent.map(({ t }) => {
    const target = resumeTarget(t);
    const film = target.film;
    const left = film.duration - target.position;
    const where = t.kind === "series" ? `${code(film)}${film.episode_title ? ` · ${film.episode_title}` : ""}` : null;
    const status = target.position > 0 ? `${minutes(left)} left` : target.again ? "Watch the last episode again" : "Up next";
    const play = el("button", {
      type: "button", class: "slip-play", html: ICONS.play,
      "aria-label": `${target.position > 0 ? "Resume" : "Play"} ${t.title}${where ? ` ${where}` : ""}`,
      onclick: event => send({ cmd: "play", film: film.id, ...(target.position ? {} : { position: 0 }) }, event.currentTarget),
    });
    return el("div", { class: "slip" },
      el("button", { type: "button", class: "slip-open", onclick: () => openBox(t.key) },
        art(t),
        el("span", {},
          el("b", {}, t.title),
          el("small", {}, [where, status].filter(Boolean).join(" · ")),
          target.position > 0 ? el("span", { class: "bar" }, barFill(target.position / film.duration)) : null)),
      play);
  }));
}

function barFill(fraction) {
  const span = el("span");
  span.style.width = `${Math.min(100, Math.max(2, fraction * 100))}%`;
  return span;
}

function renderCatalogue() {
  const q = $("#q").value.trim().toLowerCase();
  const playing = playingKey();
  const list = titles
    .filter(t => scope === "all" || playable(t))
    .filter(t => tab === "all" || t.kind === tab)
    .filter(t => !q || t.title.toLowerCase().includes(q));
  const out = [];
  let letter = "";
  for (const t of list) {
    const first = sortKey(t.title).charAt(0).toUpperCase();
    const L = /[A-Z]/.test(first) ? first : "#";
    if (L !== letter) { letter = L; out.push(el("li", { class: "letter", "aria-hidden": "true" }, L)); }
    const bits = [t.year];
    if (t.kind === "series") {
      bits.push(t.crt ? `${t.crt.length} of ${t.episodes ?? t.crt.length} episodes` : t.episodes ? `${t.episodes} episodes` : "Series");
    } else bits.push(t.crt ? (t.crt.id.endsWith("[clip]") ? "Test clip" : minutes(t.crt.duration)) : t.runtime && `${t.runtime} min`);
    const tag = playing === t.key ? el("span", { class: "tag playing" }, "Playing")
      : playable(t) ? null
      : el("span", { class: "tag" }, t.crt ? "Unavailable" : "Browse only");
    out.push(el("li", {}, el("button", {
      type: "button", class: `entry${playable(t) ? "" : " out"}`, "aria-current": playing === t.key ? "true" : null,
      onclick: () => openBox(t.key),
    }, art(t), el("span", {}, el("b", {}, t.title), el("small", {}, bits.filter(Boolean).join(" · "))), tag)));
  }
  if (!list.length) {
    const hint = q && scope === "crt" && titles.some(t => t.title.toLowerCase().includes(q))
      ? "This title isn't ready to play. Switch to All to see it." : q ? "Check the spelling, or try fewer letters." : "Nothing here yet.";
    out.push(el("li", { class: "empty" }, el("b", {}, q ? `Nothing matches “${$("#q").value.trim()}”` : "No titles"), hint));
  }
  $("#catalogue").replaceChildren(...out);
}

function renderAll() {
  join();
  renderCounts();
  renderCounter();
  renderCatalogue();
  if (openTitle && !$("#box").hidden) fillBox(openTitle, true);
  renderNow();
}

// --- the box (title details) ---------------------------------------------------

function openBox(key) {
  openTitle = key;
  fillBox(key);
  openSheet($("#box"));
}

function fillBox(key, refresh = false) {
  const t = titles.find(x => x.key === key);
  if (!t) return;
  const box = $("#box");
  const scroll = box.scrollTop;
  const facts = [t.year, t.kind === "film" ? (t.crt ? minutes(t.crt.duration) : t.runtime && `${t.runtime} min`) : t.episodes && `${t.episodes} episodes`, t.rating, ...(t.genres ?? []).slice(0, 2)]
    .filter(Boolean).map(f => el("span", {}, String(f)));
  const overview = el("p", { class: "overview clamped" }, t.overview ?? "");
  const more = t.overview && t.overview.length > 260
    ? el("button", { type: "button", class: "more", onclick: e => { overview.classList.remove("clamped"); e.currentTarget.remove(); } }, "Read more")
    : null;
  if (!more) overview.classList.remove("clamped");
  box.replaceChildren(
    el("div", { class: "grip" }),
    el("div", { class: "box" },
      art(t, "box-cover"),
      el("div", { class: "box-head" },
        el("h2", { id: "box-title" }, t.title),
        facts.length ? el("div", { class: "facts" }, facts) : null,
        t.tagline ? el("p", { class: "tagline" }, t.tagline) : null)),
    el("div", { class: "box-back" }, t.overview ? [overview, more] : null, actionsFor(t)));
  if (refresh) box.scrollTop = scroll;
}

function actionsFor(t) {
  const playing = cinema?.current;
  if (!t.crt) {
    return el("p", { class: "note out" }, "Browse only. This title is in the catalogue but doesn’t have a CRT-ready copy yet.");
  }
  if (!playable(t)) return el("p", { class: "note out" }, "Temporarily unavailable. Try again later.");
  if (!Array.isArray(t.crt)) {
    const film = t.crt;
    if (playing?.film === film.id) {
      return el("button", { type: "button", class: "cta", onclick: () => { closeSheets(); openPlayer(); } }, "Playing now: show controls");
    }
    const resume = film.resume > 0;
    return [
      el("button", { type: "button", class: "cta", html: ICONS.play, onclick: e => send({ cmd: "play", film: film.id }, e.currentTarget, true) },
        resume ? `Resume at ${clock(film.resume)}` : "Play"),
      resume ? el("button", { type: "button", class: "ghost", onclick: e => send({ cmd: "play", film: film.id, position: 0 }, e.currentTarget, true) }, "Play from the start") : null,
    ];
  }
  const target = resumeTarget(t);
  const nodes = [];
  if (target?.film.available !== false && target && !t.crt.some(ep => ep.id === playing?.film)) {
    const ep = target.film;
    nodes.push(el("button", {
      type: "button", class: "cta", html: ICONS.play,
      onclick: e => send({ cmd: "play", film: ep.id, ...(target.position ? {} : { position: 0 }) }, e.currentTarget, true),
    }, target.position > 0 ? `Resume ${code(ep)}` : `Play ${code(ep)}`));
  }
  let season = null;
  const multiSeason = new Set(t.crt.map(ep => ep.season)).size > 1;
  let list = el("ol", { class: "eps" });
  const lists = [];
  for (const ep of t.crt) {
    if (multiSeason && ep.season !== season) {
      season = ep.season;
      list = el("ol", { class: "eps" });
      lists.push(el("h3", { class: "season" }, `Season ${season}`), list);
    } else if (!lists.length) lists.push(list);
    const current = playing?.film === ep.id;
    list.append(el("li", { "aria-current": current ? "true" : null },
      el("span", {},
        el("span", { class: "code" }, code(ep)),
        el("span", { class: "name" }, ep.episode_title || `Episode ${ep.episode}`),
        el("small", {}, current ? "Playing now" : ep.resume ? `Stopped at ${clock(ep.resume)} of ${clock(ep.duration)}` : minutes(ep.duration))),
      current
        ? el("button", { type: "button", onclick: () => { closeSheets(); openPlayer(); } }, "Controls")
        : el("button", { type: "button", "aria-label": `${ep.available === false ? "Offline" : ep.resume ? "Resume" : "Play"} ${code(ep)}`, disabled: ep.available === false, onclick: e => send({ cmd: "play", film: ep.id }, e.currentTarget, true) }, ep.available === false ? "Offline" : ep.resume ? "Resume" : "Play")));
  }
  nodes.push(...lists);
  const total = t.episodes ?? t.crt.length;
  nodes.push(el("p", { class: "note" }, `${t.crt.filter(e => e.available !== false).length} of ${total} episodes ready to play.`));
  return nodes;
}

// --- sheets ----------------------------------------------------------------------

let lastFocus = null;
function openSheet(sheet) {
  if (!document.querySelector(".sheet.open")) lastFocus = document.activeElement;
  for (const other of document.querySelectorAll(".sheet.open")) if (other !== sheet) { other.classList.remove("open"); other.hidden = true; }
  const scrim = $("#scrim");
  scrim.hidden = false;
  sheet.hidden = false;
  document.body.classList.add("locked");
  requestAnimationFrame(() => { scrim.classList.add("open"); sheet.classList.add("open"); });
  sheet.scrollTop = 0;
  setTimeout(() => sheet.querySelector("button:not(.more), select")?.focus({ preventScroll: true }), 60);
}
function closeSheets() {
  const open = [...document.querySelectorAll(".sheet.open")];
  if (!open.length) return;
  $("#scrim").classList.remove("open");
  for (const sheet of open) sheet.classList.remove("open");
  document.body.classList.remove("locked");
  openTitle = null;
  setTimeout(() => {
    if (!document.querySelector(".sheet.open")) {
      $("#scrim").hidden = true;
      for (const sheet of open) sheet.hidden = true;
    }
  }, 420);
  lastFocus?.focus?.({ preventScroll: true });
}
$("#scrim").addEventListener("click", closeSheets);
document.addEventListener("keydown", e => { if (e.key === "Escape") closeSheets(); });
// Swipe a sheet down by its top to dismiss it.
for (const sheet of document.querySelectorAll(".sheet")) {
  let startY = null;
  sheet.addEventListener("touchstart", e => { startY = sheet.scrollTop <= 0 ? e.touches[0].clientY : null; }, { passive: true });
  sheet.addEventListener("touchmove", e => {
    if (startY == null) return;
    const dy = e.touches[0].clientY - startY;
    if (dy > 0) { sheet.style.transition = "none"; sheet.style.transform = `translateY(${dy}px)`; }
  }, { passive: true });
  sheet.addEventListener("touchend", e => {
    if (startY == null) return;
    const dy = e.changedTouches[0].clientY - startY;
    sheet.style.transition = sheet.style.transform = "";
    startY = null;
    if (dy > 110) closeSheets();
  });
}

// --- now playing + player ----------------------------------------------------------------

const STATES = { starting: "Starting", playing: "Playing", paused: "Paused", ended: "Finished" };

function currentInfo() {
  const current = cinema?.current;
  if (!current) return null;
  const film = cinema.films.find(f => f.id === current.film);
  const title = titles.find(t => t.key === (film?.series ?? current.film).toLowerCase());
  const heading = film?.series ?? film?.title ?? current.title;
  const sub = film?.series ? `${code(film)}${film.episode_title ? ` · ${film.episode_title}` : ""}` : film?.year ? String(film.year) : "";
  return { current, film, title, heading, sub };
}

function outputName(id) {
  return cinema?.outputs?.find(o => o.id === id)?.name ?? (id === "headphones" ? "Headphones" : "TV speaker");
}

let renderedArt = "";
function renderNow() {
  const info = currentInfo();
  const bar = $("#now");
  if (!info || info.current.state === "ended") {
    bar.hidden = true;
    if (!$("#player").hidden) closeSheets();
    return;
  }
  const { current, title, heading, sub } = info;
  bar.hidden = false;
  const artKey = title?.key ?? current.film;
  if (renderedArt !== artKey) {
    renderedArt = artKey;
    const t = title ?? { title: heading, still: current.film };
    $("#now-art").replaceWith(Object.assign(art(t), { id: "now-art" }));
    $("#player-art").replaceWith(Object.assign(art(t), { id: "player-art" }));
  }
  const paused = current.state === "paused";
  const stateText = current.error ? `Stopped: ${current.error}` : STATES[current.state] ?? current.state;
  $("#now-title").textContent = heading;
  $("#now-sub").textContent = [sub, paused ? "Paused" : null, `${clock(current.position)} / ${clock(current.duration)}`].filter(Boolean).join(" · ");
  $("#now-progress").style.width = `${Math.min(100, 100 * current.position / Math.max(1, current.duration))}%`;
  $("#now-open").setAttribute("aria-label", `${heading}. Show playback controls`);
  const toggleIcon = paused ? ICONS.play : ICONS.pause;
  for (const button of [$("#now-toggle"), $("#toggle")]) {
    if (button.dataset.icon !== toggleIcon) { button.innerHTML = toggleIcon; button.dataset.icon = toggleIcon; }
    button.setAttribute("aria-label", paused ? "Resume" : "Pause");
  }
  // The session's actual output; it falls back to the TV if the headphones are off.
  const out = (current.output ?? cinema.output) === "headphones" ? "headphones" : "tv";
  const outIcon = out === "headphones" ? ICONS.phones : ICONS.tv;
  const nowOut = $("#now-out");
  if (nowOut.dataset.icon !== outIcon) { nowOut.innerHTML = outIcon; nowOut.dataset.icon = outIcon; }
  const other = out === "tv" ? "headphones" : "tv";
  const otherAvailable = other === "tv" || cinema.outputs?.some(o => o.id === "headphones");
  nowOut.setAttribute("aria-label", `Sound: ${outputName(out)}. ${otherAvailable ? `Switch to ${outputName(other)}` : "Connect headphones"}`);

  // Player sheet
  const state = $("#player-state");
  state.textContent = stateText;
  state.classList.toggle("error", Boolean(current.error));
  $("#player-title").textContent = heading;
  $("#player-sub").textContent = sub;
  const seek = $("#seek");
  if (!seek.matches(":active") && !seek.dataset.dragging) {
    seek.max = String(Math.max(1, Math.floor(current.duration)));
    seek.value = String(Math.floor(current.position));
  }
  seek.style.setProperty("--p", `${100 * Number(seek.value) / Math.max(1, Number(seek.max))}%`);
  $("#pos").textContent = clock(seek.dataset.dragging ? Number(seek.value) : current.position);
  $("#dur").textContent = `−${clock(current.duration - (seek.dataset.dragging ? Number(seek.value) : current.position))}`;
  renderOutputs(out);
  renderTracks(info);
  renderPicture();
}

function renderOutputs(active) {
  const wrap = $("#outputs");
  const headphones = cinema.outputs?.find(o => o.id === "headphones");
  const key = JSON.stringify([active, headphones?.name ?? null, busy]);
  if (wrap.dataset.key === key) return;
  wrap.dataset.key = key;
  wrap.replaceChildren(
    el("button", { type: "button", html: ICONS.tv, "aria-pressed": String(active === "tv"), onclick: e => setOutput("tv", e.currentTarget) }, "TV"),
    el("button", {
      type: "button", html: ICONS.phones, "aria-pressed": String(active === "headphones"),
      disabled: busy, onclick: e => setOutput("headphones", e.currentTarget),
    }, headphones?.name ?? "Connect headphones"));
}

function audioLabel(track, index, all) {
  const name = LANGUAGES[track.language] ?? track.language ?? `Track ${index + 1}`;
  const same = all.filter(t => t.language === track.language).length > 1;
  return track.title && same ? `${name} · ${track.title}` : name;
}
function fillSelect(select, options, value) {
  const key = JSON.stringify(options);
  if (select.dataset.key !== key) {
    select.replaceChildren(...options.map(([v, label]) => new Option(label, String(v))));
    select.dataset.key = key;
  }
  if (document.activeElement !== select) select.value = String(value);
  select.disabled = busy || options.length < 2;
}
function renderTracks({ current, film }) {
  if (!film) return;
  fillSelect($("#audio-track"), film.audio.map((t, i, all) => [i, audioLabel(t, i, all)]), current.audio);
  fillSelect($("#subtitle-track"), [[-1, "Off"], ...film.subtitles.map((t, i) => [i, t.title || (film.subtitles.length > 1 ? `English ${i + 1}` : "English")])], current.subtitles);
}

let pictureDraft = null;
let pictureFilm = null;
function renderPicture() {
  const current = cinema?.current;
  if (pictureFilm !== current?.film) {
    pictureFilm = current?.film;
    pictureDraft = null;
  }
  const saved = current?.saturation;
  $("#picture-settings").hidden = !Number.isInteger(saved);
  if (!Number.isInteger(saved)) return;
  $("#picture-scope").textContent = `Saved for ${current.picture_scope}. Apply resumes from the same spot.`;
  const value = pictureDraft ?? saved;
  const slider = $("#saturation");
  if (Number(slider.value) !== value) slider.value = String(value);
  slider.setAttribute("aria-valuetext", `${value}%`);
  $("#saturation-value").value = `${value}%`;
  $("#picture-apply").disabled = busy || value === saved;
}
$("#saturation").addEventListener("input", e => { pictureDraft = Number(e.target.value); renderPicture(); });
for (const preset of document.querySelectorAll("[data-saturation]")) {
  preset.addEventListener("click", () => { pictureDraft = Number(preset.dataset.saturation); renderPicture(); });
}
$("#picture-form").addEventListener("submit", async e => {
  e.preventDefault();
  const current = cinema?.current;
  if (busy || !current || current.film !== pictureFilm || !Number.isInteger(current.saturation) ||
      pictureDraft === null || pictureDraft === current.saturation) return;
  const value = pictureDraft;
  await send({ cmd: "picture", film: current.film, saturation: value }, $("#picture-apply"));
  if (cinema?.current?.film === current.film && cinema.current.saturation === value && pictureDraft === value) pictureDraft = null;
  renderPicture();
});

function openPlayer() {
  pictureDraft = null;
  $("#player-feedback").textContent = "";
  renderNow();
  openSheet($("#player"));
}

// --- commands --------------------------------------------------------------------

async function send(request, button = null, closeAfter = false) {
  if (busy) return;
  busy = true;
  button?.setAttribute("aria-busy", "true");
  $("#player-feedback").textContent = "";
  try {
    const data = await api("/api/cinema", { method: "POST", body: JSON.stringify(request) });
    cinema = data;
    if (data.ok === false) throw new Error(data.error ?? "That didn't work.");
    if (closeAfter) closeSheets();
  } catch (error) {
    const message = error.name === "AbortError" || error instanceof TypeError
      ? "Couldn't reach the CRT Pi. Check it's on, then try again." : error.message;
    if (!$("#player").hidden) $("#player-feedback").textContent = message;
    else showBanner(message);
  } finally {
    busy = false;
    button?.removeAttribute("aria-busy");
    renderAll();
    schedule(800);
  }
}

function setOutput(output, button) {
  if ((cinema?.current?.output ?? cinema?.output) === output &&
      (output === "tv" || cinema?.outputs?.some(o => o.id === "headphones"))) return;
  send({ cmd: "output", output }, button);
}

let bannerTimer;
function showBanner(text) {
  const banner = $("#banner");
  banner.textContent = text;
  banner.hidden = false;
  clearTimeout(bannerTimer);
  bannerTimer = setTimeout(() => { banner.hidden = true; }, 6000);
}

$("#now-open").addEventListener("click", openPlayer);
$("#now-toggle").addEventListener("click", e => send({ cmd: cinema?.current?.state === "paused" ? "resume" : "pause" }, e.currentTarget));
$("#toggle").addEventListener("click", e => send({ cmd: cinema?.current?.state === "paused" ? "resume" : "pause" }, e.currentTarget));
$("#now-out").addEventListener("click", e => {
  const next = (cinema?.current?.output ?? cinema?.output) === "headphones" ? "tv" : "headphones";
  setOutput(next, e.currentTarget);
});
for (const button of document.querySelectorAll("[data-skip]")) {
  button.addEventListener("click", e => send({ cmd: "skip", delta: Number(button.dataset.skip) }, e.currentTarget));
}
$("#stop").addEventListener("click", e => send({ cmd: "stop" }, e.currentTarget, true));
const seek = $("#seek");
seek.addEventListener("input", () => { seek.dataset.dragging = "1"; renderNow(); });
seek.addEventListener("change", () => {
  delete seek.dataset.dragging;
  send({ cmd: "seek", position: Number(seek.value) });
});
function changeTracks() {
  send({ cmd: "tracks", audio: Number($("#audio-track").value), subtitles: Number($("#subtitle-track").value) });
}
$("#audio-track").addEventListener("change", changeTracks);
$("#subtitle-track").addEventListener("change", changeTracks);

// --- browse controls ----------------------------------------------------------------

for (const button of document.querySelectorAll("[data-scope]")) {
  button.addEventListener("click", () => {
    scope = button.dataset.scope;
    localStorage.setItem("crt-scope", scope);
    renderCounts();
    renderCatalogue();
  });
}
for (const button of document.querySelectorAll("[data-tab]")) {
  button.addEventListener("click", () => {
    tab = button.dataset.tab;
    for (const b of document.querySelectorAll("[data-tab]")) b.setAttribute("aria-pressed", String(b === button));
    renderCatalogue();
  });
}
$("#q").addEventListener("input", renderCatalogue);
$("#q").addEventListener("keydown", e => { if (e.key === "Enter") e.currentTarget.blur(); });

// --- polling -------------------------------------------------------------------------

let lastKey = "";
async function poll() {
  try {
    const data = await api("/api/cinema");
    // Full re-render only when the library or resume points change; progress updates are cheap.
    const key = JSON.stringify([data.films.map(f => [f.id, f.resume, f.last, f.available]), data.current?.film, data.current?.state, data.current?.error, data.network, data.output, data.outputs]);
    if (data.current?.error && data.current.error !== cinema?.current?.error) showBanner(data.current.error);
    cinema = data;
    if (key !== lastKey) { lastKey = key; renderAll(); } else renderNow();
    $("#banner").hidden = $("#banner").dataset.offline !== "1" ? $("#banner").hidden : true;
    delete $("#banner").dataset.offline;
  } catch {
    const banner = $("#banner");
    banner.textContent = "Can't reach the CRT Pi. Retrying…";
    banner.hidden = false;
    banner.dataset.offline = "1";
  }
  schedule();
}
function schedule(delay) {
  clearTimeout(pollTimer);
  if (document.hidden) return;
  pollTimer = setTimeout(poll, delay ?? (cinema?.current && cinema.current.state !== "ended" ? 1000 : 8000));
}
document.addEventListener("visibilitychange", () => {
  if (document.hidden) clearTimeout(pollTimer);
  else void poll();
});

(async () => {
  try {
    catalog = await api("/api/catalog");
  } catch {
    catalog = [];
  }
  await poll();
})();
