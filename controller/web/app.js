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
const ROCKER_PAUSE = '<svg class="solid" viewBox="0 0 28 28"><rect x="3" y="1" width="8.3" height="26" rx="1.15"/><rect x="17" y="1" width="8.3" height="26" rx="1.15"/></svg>';

let catalog = [];          // catalogue titles: {kind, title, year, folder, art, overview, ...}
let cinema = null;         // /api/cinema status: {current, films, outputs, output}
let titles = [];           // joined view used for rendering
let scope = localStorage.getItem("crt-scope") === "all" ? "all" : "crt";
let tab = "all";
let busy = false;
let commandVersion = 0;
let pollTimer;
let openTitle = null;
let libraryTrigger = null;
let libraryScroll = 0;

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
function tapeClock(seconds) {
  const s = Math.max(0, Math.floor(seconds ?? 0));
  return [Math.floor(s / 3600), Math.floor(s / 60) % 60, s % 60]
    .map(part => String(part).padStart(2, "0")).join(":");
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
  const initial = el("span", { class: "initial", "aria-hidden": "true",
    html: '<svg viewBox="0 0 24 24"><rect x="2" y="6" width="20" height="12" rx="1.5"/><path d="M6 18l2-3h8l2 3M7 12h10"/><circle cx="7" cy="11" r="1.4"/><circle cx="17" cy="11" r="1.4"/></svg>' });
  box.append(initial);
  if (src) {
    const img = el("img", { src, alt: "", loading: extra === "jacket" ? "lazy" : "eager", decoding: "async" });
    img.addEventListener("load", () => { img.classList.add("loaded"); initial.hidden = true; }, { once: true });
    box.append(img);
  }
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
      type: "button", class: "soft-key slip-play", html: ICONS.play,
      "aria-label": `${target.position > 0 ? "Resume" : "Play"} ${t.title}${where ? ` ${where}` : ""}`,
      onclick: event => send({ cmd: "play", film: film.id, ...(target.position ? {} : { position: 0 }) }, event.currentTarget, true),
    });
    return el("div", { class: "slip" },
      el("button", { type: "button", class: "slip-open", "data-title-key": t.key, onclick: e => openBox(t.key, e.currentTarget) },
        art(t, "resume-cover"),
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
  $("#counter").toggleAttribute("data-searching", Boolean(q));
  const playing = playingKey();
  const list = titles
    .filter(t => scope === "all" || playable(t))
    .filter(t => tab === "all" || t.kind === tab)
    .filter(t => !q || t.title.toLowerCase().includes(q));
  const out = [];
  for (const t of list) {
    const bits = [t.year];
    if (t.kind === "series") {
      bits.push(t.crt ? `${t.crt.length} of ${t.episodes ?? t.crt.length} episodes` : t.episodes ? `${t.episodes} episodes` : "Series");
    } else bits.push(t.crt ? (t.crt.id.endsWith("[clip]") ? "Test clip" : minutes(t.crt.duration)) : t.runtime && `${t.runtime} min`);
    const tag = playing === t.key ? el("span", { class: "tag playing" }, "Playing")
      : playable(t) ? null
      : el("span", { class: "tag" }, t.crt ? "Unavailable" : "Browse only");
    out.push(el("li", {}, el("button", {
      type: "button", class: `soft-key entry${playable(t) ? "" : " out"}`,
      "aria-pressed": String(openTitle === t.key),
      "aria-controls": "box",
      "data-title-key": t.key,
      onclick: e => openBox(t.key, e.currentTarget),
    }, art(t, "jacket"), el("span", { class: "entry-title" }, el("b", {}, t.title), el("small", {}, bits.filter(Boolean).join(" · "))), tag)));
  }
  if (!list.length) {
    const hint = q && scope === "crt" && titles.some(t => t.title.toLowerCase().includes(q))
      ? "This title isn't ready to play. Switch to All to see it." : q ? "Check the spelling, or try fewer letters." : "Nothing here yet.";
    out.push(el("li", { class: "empty" }, el("b", {}, q ? `Nothing matches “${$("#q").value.trim()}”` : "No titles"), hint));
  }
  $("#catalogue").replaceChildren(...out);
}

function renderAll() {
  const focused = document.activeElement;
  join();
  if (openTitle && !titles.some(title => title.key === openTitle)) showLibrary();
  renderCounts();
  renderCounter();
  renderCatalogue();
  if (openTitle && !$("#box").hidden) fillBox(openTitle, true);
  renderNow();
  if (focused?.dataset.titleKey && !focused.isConnected) {
    const replacement = [...document.querySelectorAll("[data-title-key]")]
      .find(button => button.dataset.titleKey === focused.dataset.titleKey && button.className === focused.className);
    (replacement ?? $("#q")).focus({ preventScroll: true });
  }
}

// --- the box (title details) ---------------------------------------------------

function openBox(key, trigger) {
  openTitle = key;
  libraryTrigger = trigger;
  fillBox(key);
  showView("title", $("#box-title"));
}

function fillBox(key, refresh = false) {
  const t = titles.find(x => x.key === key);
  if (!t) return;
  const box = $("#box");
  const snapshot = JSON.stringify([t, cinema?.current?.film]);
  if (refresh && box.dataset.snapshot === snapshot) return;
  box.dataset.snapshot = snapshot;
  const isExpanded = refresh && box.querySelector(".overview:not(.clamped)");
  const message = refresh ? box.querySelector(".feedback")?.textContent : "";
  const facts = [t.year, t.kind === "film" ? (t.crt ? minutes(t.crt.duration) : t.runtime && `${t.runtime} min`) : t.episodes && `${t.episodes} episodes`, t.rating, ...(t.genres ?? []).slice(0, 2)]
    .filter(Boolean).map(f => el("span", {}, String(f)));
  const overview = el("p", { class: "overview clamped" }, t.overview ?? "");
  const more = t.overview && t.overview.length > 260
    ? el("button", { type: "button", class: "more", onclick: e => { overview.classList.remove("clamped"); e.currentTarget.remove(); } }, "Read more")
    : null;
  if (!more || isExpanded) overview.classList.remove("clamped");
  $("#box-content").replaceChildren(
    el("div", { class: "box" },
      art(t, "box-cover"),
      el("div", { class: "box-head" },
        el("h2", { id: "box-title", tabindex: "-1" }, t.title),
        facts.length ? el("div", { class: "facts" }, facts) : null,
        t.tagline ? el("p", { class: "tagline" }, t.tagline) : null)),
    el("div", { class: "box-back" }, t.overview ? [overview, isExpanded ? null : more] : null, actionsFor(t)),
    el("p", { class: "feedback", role: "alert" }, message));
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
      return el("button", { type: "button", class: "cta", onclick: openPlayer }, "Playing now: show controls");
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
        ? el("button", { type: "button", onclick: openPlayer }, "Controls")
        : el("button", { type: "button", "aria-label": `${ep.available === false ? "Offline" : ep.resume ? "Resume" : "Play"} ${code(ep)}`, disabled: ep.available === false, onclick: e => send({ cmd: "play", film: ep.id }, e.currentTarget, true) }, ep.available === false ? "Offline" : ep.resume ? "Resume" : "Play")));
  }
  nodes.push(...lists);
  const total = t.episodes ?? t.crt.length;
  nodes.push(el("p", { class: "note" }, `${t.crt.filter(e => e.available !== false).length} of ${total} episodes ready to play.`));
  return nodes;
}

// --- remote and library -------------------------------------------------------

function showView(view, focus = null) {
  const store = $("#store");
  if (store.dataset.view === "library") libraryScroll = window.scrollY;
  store.dataset.view = view;
  $("#player").hidden = view !== "remote";
  $("#library-view").hidden = view === "remote";
  $(".library").hidden = view !== "library";
  $("#box").hidden = view !== "title";
  if (focus) {
    window.scrollTo(0, view === "library" ? libraryScroll : 0);
    focus.focus({ preventScroll: true });
  }
}

function showLibrary() {
  const key = libraryTrigger?.dataset.titleKey;
  const triggerClass = libraryTrigger?.matches(".slip-open") ? ".slip-open" : ".entry";
  const replacement = key && [...document.querySelectorAll(triggerClass)]
    .find(button => button.dataset.titleKey === key);
  openTitle = null;
  showView("library", replacement || $("#library-title"));
  for (const button of document.querySelectorAll(".entry[aria-pressed=true]")) {
    button.setAttribute("aria-pressed", "false");
  }
}

function openPlayer() {
  openTitle = null;
  showView("remote", $("#browse"));
}

$("#browse").addEventListener("click", showLibrary);
$("#shelves-back").addEventListener("click", showLibrary);
$("#remote-back").addEventListener("click", openPlayer);
document.addEventListener("keydown", event => {
  if (event.key !== "Escape" || $("#settings").open) return;
  if ($("#store").dataset.view === "title") showLibrary();
  else if ($("#store").dataset.view === "library") openPlayer();
});
$("#settings-open").addEventListener("click", () => {
  pictureDraft = null;
  $("#settings-feedback").textContent = "";
  renderPicture();
  $("#settings").showModal();
});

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
function setText(node, value) {
  if (node.textContent !== value) node.textContent = value;
}

function renderNow() {
  const info = currentInfo();
  const active = Boolean(info && info.current.state !== "ended");
  const player = $("#player");
  const bar = $("#now");
  const seek = $("#seek");
  bar.hidden = !active;
  seek.disabled = !active;
  $("#settings-open").disabled = !active;
  for (const button of document.querySelectorAll("[data-skip]")) button.disabled = !active;

  const current = active ? info.current : null;
  const output = (current?.output ?? cinema?.output) === "headphones" ? "headphones" : "tv";
  renderOutputs(output);
  if (!current) {
    if ($("#settings").open) $("#settings").close();
    player.dataset.state = cinema ? "idle" : "connecting";
    setText($("#player-title"), "CRT Video");
    setText($("#player-state"), cinema ? "Nothing playing" : "Connecting");
    setText($("#toggle-label"), "Pick a title");
    $("#toggle").setAttribute("aria-label", "Pick a title");
    $("#toggle-icon").innerHTML = ICONS.play;
    $("#toggle-icon").dataset.icon = ICONS.play;
    seek.value = "0";
    $("#seek-track").style.setProperty("--p", "0%");
    setText($("#pos"), "00:00:00");
    setText($("#dur"), "00:00:00");
    return;
  }

  const { title, heading, sub } = info;
  const paused = current.state === "paused";
  const stateText = current.error ? `Stopped: ${current.error}` : STATES[current.state] ?? current.state;
  const filmLabel = sub ? `${heading} (${sub})` : heading;
  player.dataset.state = current.error ? "error" : current.state;
  setText($("#player-title"), filmLabel);
  setText($("#player-state"), stateText);
  setText($("#now-title"), heading);
  setText($("#now-state"), current.error ? "Playback error" : paused ? "Paused" : "Now playing");
  setText($("#now-sub"), [sub, `${clock(current.position)} / ${clock(current.duration)}`].filter(Boolean).join(" · "));
  $("#now-open").setAttribute("aria-label", `${heading}. Show playback controls`);

  const artKey = title?.key ?? current.film;
  if (renderedArt !== artKey) {
    renderedArt = artKey;
    $("#now-art").replaceWith(Object.assign(art(title ?? { title: heading, still: current.film }), { id: "now-art" }));
  }
  const action = paused ? "Resume" : "Pause";
  const toggleIcon = paused ? ICONS.play : ICONS.pause;
  for (const [icon, markup] of [[$("#now-toggle"), toggleIcon], [$("#toggle-icon"), paused ? ICONS.play : ROCKER_PAUSE]]) {
    if (icon.dataset.icon !== markup) {
      icon.innerHTML = markup;
      icon.dataset.icon = markup;
    }
  }
  setText($("#toggle-label"), action);
  $("#toggle").setAttribute("aria-label", action);
  $("#now-toggle").setAttribute("aria-label", action);
  $("#now-out").innerHTML = output === "headphones" ? ICONS.phones : ICONS.tv;
  const other = output === "tv" ? "headphones" : "tv";
  const otherAvailable = other === "tv" || cinema.outputs?.some(o => o.id === "headphones");
  $("#now-out").setAttribute("aria-label", `Sound: ${outputName(output)}. ${otherAvailable ? `Switch to ${outputName(other)}` : "Connect headphones"}`);

  const duration = Math.max(1, Math.floor(current.duration));
  if (!seek.dataset.dragging) {
    seek.max = String(duration);
    seek.value = String(Math.floor(current.position));
  }
  const position = seek.dataset.dragging ? Number(seek.value) : current.position;
  const progress = Math.min(1, Math.max(0, position / duration));
  $("#seek-track").style.setProperty("--p", `${100 * progress}%`);
  seek.setAttribute("aria-valuetext", `${tapeClock(position)} of ${tapeClock(current.duration)}`);
  $("#now-progress").style.transform = `scaleX(${progress})`;
  setText($("#pos"), tapeClock(position));
  setText($("#dur"), tapeClock(current.duration));
  renderTracks(info);
  renderPicture();
}

function renderOutputs(active) {
  for (const button of $("#outputs").querySelectorAll("[data-output]")) {
    const output = button.dataset.output;
    const available = output === "tv" || cinema?.outputs?.some(o => o.id === output);
    button.disabled = !cinema;
    button.setAttribute("aria-pressed", String(active === output));
    button.setAttribute("aria-label", available ? outputName(output) : "Connect headphones");
  }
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

// --- commands --------------------------------------------------------------------

async function send(request, button = null, showPlayback = false) {
  if (busy) return;
  busy = true;
  commandVersion += 1;
  button?.setAttribute("aria-busy", "true");
  $("#player-feedback").textContent = "";
  $("#settings-feedback").textContent = "";
  try {
    const data = await api("/api/cinema", { method: "POST", body: JSON.stringify(request) });
    if (data.ok === false) throw new Error(data.error ?? "That didn't work.");
    cinema = data;
    if (request.cmd === "stop") {
      $("#settings").close();
      $("#toggle").focus({ preventScroll: true });
    } else if (request.cmd === "play" && showPlayback) {
      openPlayer();
    }
  } catch (error) {
    const message = error.name === "AbortError" || error instanceof TypeError
      ? "Couldn't reach the CRT Pi. Check it's on, then try again." : error.message;
    if ($("#settings").open) $("#settings-feedback").textContent = message;
    else if (!$("#player").hidden) $("#player-feedback").textContent = message;
    else if (openTitle) $("#box-content .feedback").textContent = message;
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
// Match taps to the molded silhouette while keeping native keyboard activation.
const rockerSkin = $("#rocker-skin");
const hitResolution = 80;
let rockerAlpha;
function readRockerAlpha() {
  if (!rockerSkin.naturalWidth) return;
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = hitResolution;
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  if (!ctx) return;
  ctx.drawImage(rockerSkin, 0, 0, hitResolution, hitResolution);
  rockerAlpha = ctx.getImageData(0, 0, hitResolution, hitResolution).data;
}
if (rockerSkin.complete) readRockerAlpha();
else rockerSkin.addEventListener("load", readRockerAlpha, { once: true });

$("#toggle").addEventListener("click", e => {
  if (e.detail && rockerAlpha) {
    const bounds = rockerSkin.getBoundingClientRect();
    const x = Math.floor(hitResolution * (e.clientX - bounds.left) / bounds.width);
    const y = Math.floor(hitResolution * (e.clientY - bounds.top) / bounds.height);
    if (x < 0 || y < 0 || x >= hitResolution || y >= hitResolution ||
        rockerAlpha[(y * hitResolution + x) * 4 + 3] < 64) return;
  }
  const state = cinema?.current?.state;
  if (!state || state === "ended") showLibrary();
  else send({ cmd: state === "paused" ? "resume" : "pause" }, e.currentTarget);
});
for (const button of $("#outputs").querySelectorAll("[data-output]")) {
  button.addEventListener("click", () => setOutput(button.dataset.output, button));
}
$("#now-out").addEventListener("click", e => {
  const next = (cinema?.current?.output ?? cinema?.output) === "headphones" ? "tv" : "headphones";
  setOutput(next, e.currentTarget);
});
for (const button of document.querySelectorAll("[data-skip]")) {
  button.addEventListener("click", e => send({ cmd: "skip", delta: Number(button.dataset.skip) }, e.currentTarget));
}
$("#stop").addEventListener("click", e => send({ cmd: "stop" }, e.currentTarget));
const seek = $("#seek");
seek.addEventListener("input", () => { seek.dataset.dragging = "1"; renderNow(); });
seek.addEventListener("pointercancel", () => { delete seek.dataset.dragging; renderNow(); });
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
  if (busy) return;
  const version = commandVersion;
  const connection = $("#connection");
  try {
    const data = await api("/api/cinema");
    if (version !== commandVersion || busy) return;
    // Full re-render only when the library or resume points change; progress updates are cheap.
    const key = JSON.stringify([data.films.map(f => [f.id, f.resume, f.last, f.available]), data.current?.film, data.current?.state, data.current?.error, data.network, data.output, data.outputs]);
    if (data.current?.error && data.current.error !== cinema?.current?.error) showBanner(data.current.error);
    cinema = data;
    if (key !== lastKey) { lastKey = key; renderAll(); } else renderNow();
    $("#banner").hidden = $("#banner").dataset.offline !== "1" ? $("#banner").hidden : true;
    delete $("#banner").dataset.offline;
    if (connection.dataset.state !== "online") {
      connection.dataset.state = "online";
      connection.textContent = "CRT connected";
    }
  } catch {
    if (version !== commandVersion || busy) return;
    if (connection.dataset.state !== "offline") {
      connection.dataset.state = "offline";
      connection.textContent = "CRT offline";
    }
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
