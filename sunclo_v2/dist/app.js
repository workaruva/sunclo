const API = "https://music.satanicvpn.xyz";
const tauriInvoke = (cmd, args = {}) => {
  if (window.__TAURI__ && window.__TAURI__.core && window.__TAURI__.core.invoke) {
    return window.__TAURI__.core.invoke(cmd, args).catch(() => {});
  }
  return Promise.resolve();
};

const winMin = () => tauriInvoke("win_minimize");
const winMax = () => tauriInvoke("win_toggle_maximize");
const winClose = () => tauriInvoke("win_close");
const openExternal = (url) => tauriInvoke("open_external", { url });

const ICON_PLAY = '<svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor"><path d="M8 5v14l11-7z"/></svg>';
const ICON_PAUSE = '<svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor"><rect x="6" y="5" width="4" height="14" rx="1"/><rect x="14" y="5" width="4" height="14" rx="1"/></svg>';
const DEFAULT_COV = API + "/app-icon.svg";

let TOKEN = localStorage.getItem("sunclo2_token") || "";
let USER = localStorage.getItem("sunclo2_user") || "";
let NICK = localStorage.getItem("sunclo2_nick") || "";
let AVATAR_URL = "";
let SYNC_PAYLOAD = {};
let SHARED_PLS = [];

let QUEUE = [];
let CUR_IDX = -1;
let CUR_TRACK = null;
let SHUFFLE = false;
let REPEAT = false;
let AUTH_MODE = "login";
let FEED_ID = "";
let FEED_PAGE = 0;
let FEED_LOADING = false;
let FEED_EXHAUSTED = false;
let FEED_KEYS = new Set();
let ACTIVE_USER_PLAYLIST = "";
let DRAWER_TAB = "lyrics";

let LRC_LINES = [];
let ACTIVE_LRC_IDX = -1;
let LAST_TICK = 0;
let UNSYNCED_SECS = 0;
let SEEK_DRAGGING = false;

// Двойной потоковый движок: activeAudio играет, preloadAudio держит готовым следующий трек
let activeAudio = document.getElementById("audMain");
let preloadAudio = document.getElementById("audPreload");
let preloadedUrl = "";
const prefetchedKeys = new Set();
const coverCache = {};

function hdrs() {
  const h = { "Content-Type": "application/json" };
  if (TOKEN) h["Authorization"] = "Bearer " + TOKEN;
  return h;
}
async function fetchJsonRetry(url, opts = {}, retries = 2) {
  let lastErr = null;
  for (let attempt = 0; attempt <= retries; attempt++) {
    const ctrl = new AbortController();
    const tmr = setTimeout(() => ctrl.abort(), 9000);
    try {
      const r = await fetch(url, { ...opts, signal: ctrl.signal });
      clearTimeout(tmr);
      if (!r.ok) throw new Error("HTTP " + r.status);
      return await r.json();
    } catch (e) {
      clearTimeout(tmr);
      lastErr = e;
      if (attempt < retries) await new Promise((res) => setTimeout(res, 700 * (attempt + 1)));
    }
  }
  throw lastErr || new Error("Network error");
}
function absUrl(u) {
  if (!u) return DEFAULT_COV;
  if (u.startsWith("http://") || u.startsWith("https://")) return u;
  return API + (u.startsWith("/") ? u : "/" + u);
}
function fmtTime(s) {
  s = Math.max(0, Math.floor(s || 0));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}
function fmtMins(sec) {
  sec = Math.max(0, Number(sec || 0));
  if (sec > 0 && sec < 60) return `${Math.round(sec)} сек`;
  const m = Math.round(sec / 60);
  return m >= 60 ? `${Math.floor(m / 60)} ч ${m % 60} мин` : `${m} мин`;
}
function parseArtists(str) {
  if (!str) return [];
  const raw = String(str)
    .replace(/\s+(?:feat\.?|ft\.?|featuring)\s+/gi, ",")
    .replace(/\s*[&,×]\s*/g, ",")
    .replace(/\s+x\s+/gi, ",");
  const out = [];
  for (const part of raw.split(",")) {
    const clean = part.trim();
    if (clean && !out.some((x) => x.toLowerCase() === clean.toLowerCase())) out.push(clean);
  }
  return out;
}
function openArtistPage(name) {
  if (!name) return;
  toggleDrawer(false);
  openChart("artist:" + encodeURIComponent(name), name);
}
function openCollabTracks(artistStr) {
  const list = parseArtists(artistStr);
  if (!list.length) return;
  toggleDrawer(false);
  const q = list.join(" ");
  openChart(encodeURIComponent(q), "Совместные: " + list.join(" & "));
}
function renderArtistLinksHtml(artistStr, showCollab = false) {
  const list = parseArtists(artistStr);
  if (!list.length) return escHtml(artistStr || "Sunclo");
  const links = list.map((a) => {
    const esc = a.replace(/\\/g, "\\\\").replace(/'/g, "\\'");
    return `<span class="art-link" onclick="event.stopPropagation();openArtistPage('${esc}')">${escHtml(a)}</span>`;
  }).join(", ");
  if (showCollab && list.length >= 2) {
    const escAll = String(artistStr || "").replace(/\\/g, "\\\\").replace(/'/g, "\\'");
    return `<div>${links}</div><button class="collab-pill" onclick="event.stopPropagation();openCollabTracks('${escAll}')">Совместные треки →</button>`;
  }
  return links;
}
function toast(msg) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.add("show");
  clearTimeout(window._tTmr);
  window._tTmr = setTimeout(() => el.classList.remove("show"), 2600);
}
function escHtml(s) {
  return String(s || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

// --- Навигация и модалки ---
function nav(view) {
  ["home", "list", "profile", "friends", "soundboard", "history", "settings"].forEach((v) => {
    const el = document.getElementById("view-" + v);
    if (el) el.classList.toggle("hide", v !== view);
  });
  document.getElementById("mainScroll").scrollTop = 0;
}
function closeModal(id) {
  document.getElementById(id).classList.add("hide");
}
function toggleDrawer(force) {
  const dr = document.getElementById("trackDrawer");
  const next = typeof force === "boolean" ? force : !dr.classList.contains("open");
  dr.classList.toggle("open", next);
  if (next && ACTIVE_LRC_IDX >= 0) {
    const act = dr.querySelector(".lrc-line.active");
    if (act) act.scrollIntoView({ behavior: "smooth", block: "center" });
  }
}

// --- Аккаунт и облачная синхронизация ---
function updateUserUI() {
  const txt = document.getElementById("topUserTxt");
  const av = document.getElementById("topAv");
  txt.textContent = TOKEN ? (NICK || USER || "Профиль") : "Войти";
  if (TOKEN && AVATAR_URL) {
    av.src = absUrl(AVATAR_URL);
    av.style.display = "block";
    av.onerror = () => { av.style.display = "none"; };
  } else {
    av.style.display = "none";
  }
}
function onUserClick() {
  if (TOKEN) { openProfile(); return; }
  setAuthMode("login");
  document.getElementById("authModal").classList.remove("hide");
}
function setAuthMode(m) {
  AUTH_MODE = m;
  const reg = m === "reg";
  document.getElementById("authTitle").textContent = reg ? "Регистрация в Sunclo" : "Вход в Sunclo";
  document.getElementById("tabLogin").classList.toggle("active", !reg);
  document.getElementById("tabReg").classList.toggle("active", reg);
  document.getElementById("aEmailRow").classList.toggle("hide", !reg);
  document.getElementById("aCode").classList.toggle("hide", !reg);
  document.getElementById("aMsg").textContent = "";
}
async function sendCode() {
  const email = document.getElementById("aEmail").value.trim();
  const r = await fetch(API + "/api/auth/send-code", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, purpose: "register" }),
  });
  const d = await r.json().catch(() => ({}));
  const m = document.getElementById("aMsg");
  m.style.color = r.ok ? "#34D399" : "#FDA4AF";
  m.textContent = r.ok ? "Код отправлен на почту!" : (d.detail || "Ошибка");
}
async function submitAuth() {
  const u = document.getElementById("aUser").value.trim();
  const p = document.getElementById("aPass").value;
  const body = AUTH_MODE === "reg"
    ? { username: u, password: p, nickname: u, email: document.getElementById("aEmail").value.trim(), code: document.getElementById("aCode").value.trim() }
    : { username: u, password: p };
  const r = await fetch(API + (AUTH_MODE === "reg" ? "/api/auth/register" : "/api/auth/login"), {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const d = await r.json().catch(() => ({}));
  if (!r.ok) {
    document.getElementById("aMsg").style.color = "#FDA4AF";
    document.getElementById("aMsg").textContent = d.detail || "Ошибка входа";
    return;
  }
  TOKEN = d.token || "";
  USER = d.username || "";
  NICK = d.nickname || USER;
  localStorage.setItem("sunclo2_token", TOKEN);
  localStorage.setItem("sunclo2_user", USER);
  localStorage.setItem("sunclo2_nick", NICK);
  closeModal("authModal");
  await fetchSyncState();
  loadHomeCovers();
  toast(`Вход выполнен: ${NICK || USER}`);
}
function doLogout() {
  TOKEN = ""; USER = ""; NICK = ""; AVATAR_URL = ""; SYNC_PAYLOAD = {}; SHARED_PLS = [];
  localStorage.removeItem("sunclo2_token");
  localStorage.removeItem("sunclo2_user");
  localStorage.removeItem("sunclo2_nick");
  updateUserUI();
  renderSidebar();
  nav("home");
  toast("Вы вышли из аккаунта");
}

async function fetchSyncState() {
  if (!TOKEN) { renderSidebar(); return {}; }
  try {
    const [syncR, spR] = await Promise.all([
      fetch(API + "/api/sync", { headers: hdrs() }),
      fetch(API + "/api/shared-playlists", { headers: hdrs() }).catch(() => null),
    ]);
    if (syncR.status === 401) { doLogout(); return {}; }
    const d = await syncR.json().catch(() => ({}));
    if (d.username) { USER = d.username; localStorage.setItem("sunclo2_user", USER); }
    if (d.nickname) { NICK = d.nickname; localStorage.setItem("sunclo2_nick", NICK); }
    AVATAR_URL = d.avatar_url || "";
    SYNC_PAYLOAD = d.payload || {};
    if (SYNC_PAYLOAD.theme_id && !localStorage.getItem("sunclo2_theme")) {
      applyTheme(SYNC_PAYLOAD.theme_id, false);
    }
    if (spR && spR.ok) {
      const sp = await spR.json().catch(() => ({}));
      SHARED_PLS = sp.playlists || [];
    }
    updateUserUI();
    renderSidebar();
    updateFavBtn();
    return d;
  } catch (e) {
    return {};
  }
}
async function pushSyncState() {
  if (!TOKEN) return;
  try {
    await fetch(API + "/api/sync", {
      method: "PUT", headers: hdrs(), body: JSON.stringify({ payload: SYNC_PAYLOAD }),
    });
  } catch (e) {}
}

// --- Сайдбар (Медиатека: Любимые, Личные, Общие плейлисты) ---
function renderSidebar() {
  const el = document.getElementById("sidebarList");
  const pads = Array.isArray(SYNC_PAYLOAD.pads) ? SYNC_PAYLOAD.pads : [];
  const favs = pads.filter((p) => p.favorite);
  const plSet = new Set(Array.isArray(SYNC_PAYLOAD.playlists) ? SYNC_PAYLOAD.playlists : []);
  pads.forEach((p) => (p.playlists || []).forEach((n) => { if (n) plSet.add(n); }));
  const pls = Array.from(plSet);

  const heartIco = '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 21s-7-4.5-9.2-8.7C1 8.8 3.2 5 6.8 5c2.1 0 3.7 1.1 5.2 2.8C13.5 6.1 15.1 5 17.2 5 20.8 5 23 8.8 21.2 12.3 19 16.5 12 21 12 21z"/></svg>';
  const padIco = '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><rect x="3" y="3" width="7" height="7" rx="1.8"/><rect x="14" y="3" width="7" height="7" rx="1.8"/><rect x="3" y="14" width="7" height="7" rx="1.8"/><rect x="14" y="14" width="7" height="7" rx="1.8"/></svg>';
  const offIco = '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><path d="M12 3v12"/><polyline points="7 10 12 15 17 10"/><path d="M5 20h14"/></svg>';
  const noteIco = '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/></svg>';
  const grpIco = '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><circle cx="9" cy="8" r="3.5"/><path d="M2.5 19c1.2-3.5 11.8-3.5 13 0"/><circle cx="17.5" cy="9.5" r="2.8"/><path d="M15.5 19c.7-2.2 5.3-2.5 6 0"/></svg>';

  let html = `
    <div class="sb-item" title="SoundPad (${LOCAL_PADS.length} звуков)" onclick="openSoundboard()">
      <div class="sb-ico">${padIco}</div>
      <div class="sb-meta"><div class="sb-t">SoundPad</div><div class="sb-s">${LOCAL_PADS.length} звуков</div></div>
    </div>
    <div class="sb-item" title="Офлайн-кэш ПК (${CACHED_TRACKS.length} треков · 0.01с)" onclick="openOfflineCache()">
      <div class="sb-ico">${offIco}</div>
      <div class="sb-meta"><div class="sb-t">Офлайн-кэш ПК</div><div class="sb-s">${CACHED_TRACKS.length} треков · 0.01с</div></div>
    </div>
    <div class="sb-item" title="Любимые треки (${favs.length})" onclick="openFavs()">
      <div class="sb-ico fav">${heartIco}</div>
      <div class="sb-meta"><div class="sb-t">Любимые треки</div><div class="sb-s">${favs.length} треков</div></div>
    </div>`;

  const missingPlCovers = [];
  pls.forEach((nm, idx) => {
    const plPads = pads.filter((p) => (p.playlists || []).includes(nm));
    const cnt = plPads.length;
    const cov = plPads.find((p) => p.cover_url)?.cover_url;
    const icoHtml = cov ? `<img src="${absUrl(cov)}" loading="lazy" alt="">` : noteIco;
    if (!cov && plPads.length) {
      missingPlCovers.push({ domId: `sb-pl-ico-${idx}`, pad: plPads[0] });
    }
    const esc = nm.replace(/\\/g, "\\\\").replace(/'/g, "\\'");
    html += `
      <div class="sb-item" title="${escHtml(nm)} (${cnt})" onclick="openUserPlaylist('${esc}')">
        <div id="sb-pl-ico-${idx}" class="sb-ico">${icoHtml}</div>
        <div class="sb-meta"><div class="sb-t">${escHtml(nm)}</div><div class="sb-s">Плейлист · ${cnt}</div></div>
      </div>`;
  });

  SHARED_PLS.forEach((sp) => {
    const esc = (sp.name || "").replace(/'/g, "");
    html += `
      <div class="sb-item" title="${escHtml(sp.name)} (Общий · ${sp.track_count})" onclick="openShared('${sp.id}','${esc}')">
        <div class="sb-ico">${grpIco}</div>
        <div class="sb-meta"><div class="sb-t">${escHtml(sp.name)}</div><div class="sb-s">Общий · ${sp.track_count}</div></div>
      </div>`;
  });

  el.innerHTML = html;

  // Автоподгрузка недостающих обложек плейлистов в Медиатеке
  if (missingPlCovers.length) {
    missingPlCovers.slice(0, 12).forEach(async ({ domId, pad }) => {
      const u = await fetchTrackCover(pad.name, pad.artist);
      if (!u) return;
      pad.cover_url = u;
      const box = document.getElementById(domId);
      if (box) box.innerHTML = `<img src="${absUrl(u)}" loading="lazy" alt="">`;
    });
  }
}

function createPlaylist() {
  if (!TOKEN) { onUserClick(); return; }
  document.getElementById("newPlName").value = "";
  document.getElementById("newPlUrl").value = "";
  document.getElementById("newPlMsg").textContent = "";
  document.getElementById("newPlSubmitBtn").disabled = false;
  document.getElementById("newPlSubmitBtn").textContent = "Создать";
  document.getElementById("createPlModal").classList.remove("hide");
  setTimeout(() => document.getElementById("newPlName").focus(), 40);
}

async function submitCreatePlaylist() {
  const nmInp = document.getElementById("newPlName").value.trim();
  const urlInp = document.getElementById("newPlUrl").value.trim();
  const msg = document.getElementById("newPlMsg");
  const btn = document.getElementById("newPlSubmitBtn");
  if (!nmInp && !urlInp) {
    msg.textContent = "Введите название плейлиста или ссылку для импорта";
    return;
  }
  btn.disabled = true;
  msg.style.color = "#38BDF8";
  msg.textContent = urlInp ? "Импортируем плейлист..." : "Создаём...";
  try {
    await fetchSyncState();
    SYNC_PAYLOAD.playlists = Array.isArray(SYNC_PAYLOAD.playlists) ? SYNC_PAYLOAD.playlists : [];
    SYNC_PAYLOAD.pads = Array.isArray(SYNC_PAYLOAD.pads) ? SYNC_PAYLOAD.pads : [];
    let finalName = nmInp;
    if (urlInp) {
      const r = await fetch(API + "/api/import-playlist", {
        method: "POST", headers: hdrs(), body: JSON.stringify({ url: urlInp }),
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) {
        msg.style.color = "#FDA4AF";
        msg.textContent = d.detail || "Не удалось разобрать ссылку";
        btn.disabled = false;
        return;
      }
      if (!finalName) finalName = (d.name || "Импорт плейлиста").trim();
      for (const tr of (d.tracks || [])) {
        const tn = (tr.title || "").trim(), an = (tr.artist || "").trim();
        if (!tn) continue;
        let pad = SYNC_PAYLOAD.pads.find((p) => (p.name || "").toLowerCase() === tn.toLowerCase() && (p.artist || "").toLowerCase() === an.toLowerCase());
        if (!pad) {
          SYNC_PAYLOAD.pads.push({ name: tn, artist: an, cover_url: tr.thumbnail || "", favorite: false, playlists: [finalName] });
        } else {
          pad.playlists = Array.isArray(pad.playlists) ? pad.playlists : [];
          if (!pad.playlists.includes(finalName)) pad.playlists.push(finalName);
          if (tr.thumbnail && !pad.cover_url) pad.cover_url = tr.thumbnail;
        }
      }
    }
    if (finalName && !SYNC_PAYLOAD.playlists.includes(finalName)) {
      SYNC_PAYLOAD.playlists.push(finalName);
    }
    await pushSyncState();
    closeModal("createPlModal");
    renderSidebar();
    toast(urlInp ? `Импортирован плейлист «${finalName}»` : `Создан плейлист «${finalName}»`);
    if (finalName) openUserPlaylist(finalName);
  } catch (e) {
    msg.style.color = "#FDA4AF";
    msg.textContent = "Ошибка сети";
    btn.disabled = false;
  }
}

function openFavs() {
  if (!TOKEN) { onUserClick(); return; }
  const pads = Array.isArray(SYNC_PAYLOAD.pads) ? SYNC_PAYLOAD.pads : [];
  const trs = pads.filter((p) => p.favorite).map((p) => ({
    title: p.name, artist: p.artist || "", thumbnail: p.cover_url ? absUrl(p.cover_url) : "",
    search_query: `${p.artist || ""} - ${p.name}`,
  }));
  showTrackList("Любимые треки", `${trs.length} треков`, trs);
}
function openUserPlaylist(name) {
  const pads = Array.isArray(SYNC_PAYLOAD.pads) ? SYNC_PAYLOAD.pads : [];
  const trs = pads.filter((p) => (p.playlists || []).includes(name)).map((p) => ({
    title: p.name, artist: p.artist || "", thumbnail: p.cover_url ? absUrl(p.cover_url) : "",
    search_query: `${p.artist || ""} - ${p.name}`,
  }));
  showTrackList(name, `Личный плейлист · ${trs.length} треков`, trs, "", name);
}
async function openShared(pid, name) {
  nav("list");
  document.getElementById("listTitle").textContent = name;
  document.getElementById("listSub").textContent = "Загрузка...";
  const d = await fetch(API + "/api/shared-playlists/" + pid, { headers: hdrs() }).then((r) => r.json()).catch(() => ({ tracks: [] }));
  const trs = (d.tracks || []).map((t) => ({ ...t, thumbnail: t.thumbnail || t.cover_url ? absUrl(t.thumbnail || t.cover_url) : "" }));
  showTrackList(name, `Общий плейлист · ${trs.length} треков`, trs);
}

// --- Главная: Чарты, Моя Волна, Исполнители ---
const CUBES = [
  { id: "for_you", title: "Моя Волна · Для тебя", sub: "Персональный микс", grad: "linear-gradient(135deg,#0EA5E9,#6366F1)" },
  { id: "ru_chart", title: "Топ России", sub: "Топ-100 РФ", grad: "linear-gradient(135deg,#EF4444,#3B82F6)" },
  { id: "en_chart", title: "Мировой топ", sub: "Global hits", grad: "linear-gradient(135deg,#6366F1,#06B6D4)" },
  { id: "phonk", title: "Фонк", sub: "Drift & Phonk", grad: "linear-gradient(135deg,#9333EA,#F43F5E)" },
  { id: "electro", title: "Электроника", sub: "EDM & House", grad: "linear-gradient(135deg,#F59E0B,#EA580C)" },
  { id: "en_songs", title: "Англ. хиты", sub: "Pop & R&B", grad: "linear-gradient(135deg,#10B981,#0EA5E9)" },
];

async function loadCubeCollage(cid) {
  try {
    let tracks = [];
    if (cid === "for_you" && TOKEN) {
      const r = await fetch(API + "/api/recommendations", { headers: hdrs() }).then((x) => x.json()).catch(() => ({}));
      tracks = r.tracks || [];
    }
    if (tracks.length < 4) {
      const target = cid === "for_you" ? "ru_chart" : cid;
      const r = await fetch(API + "/api/charts/" + target).then((x) => x.json()).catch(() => ({}));
      tracks = r.tracks || [];
    }
    const imgs = [];
    for (const t of tracks) {
      const u = t.thumbnail ? absUrl(t.thumbnail) : "";
      if (u && !imgs.includes(u)) imgs.push(u);
      if (imgs.length >= 4) break;
    }
    if (imgs.length) {
      const box = document.getElementById("cube-art-" + cid);
      if (box) {
        box.className = "cube-art-in grid4";
        box.innerHTML = [0, 1, 2, 3].map((i) => `<img src="${imgs[i % imgs.length]}" loading="lazy" alt="">`).join("");
      }
    }
  } catch (e) {}
}
function loadHomeCovers() {
  CUBES.forEach((c) => loadCubeCollage(c.id));
}

async function initHome() {
  updateUserUI();
  document.getElementById("homeCubes").innerHTML = CUBES.map((c) => `
    <div class="cube" onclick="${c.id === "for_you" ? "openForYou()" : `openChart('${c.id}','${c.title}')`}">
      <div class="cube-art" style="background:${c.grad}">
        <div id="cube-art-${c.id}" class="cube-art-in">${c.title.split(" ")[0]}</div>
        <div class="cube-play">${ICON_PLAY}</div>
      </div>
      <div class="cube-t">${c.title}</div>
      <div class="cube-s">${c.sub}</div>
    </div>`).join("");

  if (TOKEN) await fetchSyncState();
  else renderSidebar();

  try {
    const boot = await fetchJsonRetry(API + "/api/home/bootstrap", {}, 2);
    const netBar = document.getElementById("netRetryBar");
    if (netBar) netBar.classList.add("hide");
    clearTimeout(window._netRetryTmr);

    // 1. Обложки кубов (уже пришли в одном ответе!)
    const covers = boot.cube_covers || {};
    CUBES.forEach((c) => {
      const imgs = (covers[c.id] || []).map((u) => absUrl(u));
      if (imgs.length) {
        const box = document.getElementById("cube-art-" + c.id);
        if (box) {
          box.className = "cube-art-in grid4";
          box.innerHTML = [0, 1, 2, 3].map((i) => `<img src="${imgs[i % imgs.length]}" loading="lazy" alt="">`).join("");
        }
      }
    });

    // 2. Популярные исполнители (фото уже включены!)
    const list = boot.artists || [];
    document.getElementById("homeArtists").innerHTML = list.map((a, i) => `
      <div class="art-card" onclick="openChart('artist:${encodeURIComponent(a.name)}','${a.name.replace(/'/g, "")}')">
        <div id="art-av-${i}" class="art-av" style="background:linear-gradient(135deg,${a.c1},${a.c2})">
          ${a.photo_url ? `<img src="${absUrl(a.photo_url)}" loading="lazy" alt="">` : a.name[0]}
        </div>
        <div class="art-name">${escHtml(a.name)}</div>
        <div class="art-tag">${escHtml(a.tag || "")}</div>
      </div>`).join("");

    // 3. Объявления
    const b = (boot.announcements || []).find((x) => x.kind === "banner");
    if (b) {
      document.getElementById("bnTitle").textContent = b.title;
      document.getElementById("bnBody").textContent = b.body;
      document.getElementById("bannerBox").classList.remove("hide");
    }
  } catch (e) {
    const netBar = document.getElementById("netRetryBar");
    if (netBar) netBar.classList.remove("hide");
    clearTimeout(window._netRetryTmr);
    window._netRetryTmr = setTimeout(retryHomeLoad, 4000);
  }
}

// --- Списки треков, поиск, автоподгрузка обложек ---
async function fetchTrackCover(title, artist) {
  const k = `${(artist || "").toLowerCase()}||${(title || "").toLowerCase()}`;
  if (k in coverCache) return coverCache[k];
  try {
    const r = await fetch(`${API}/api/track_cover?title=${encodeURIComponent(title || "")}&artist=${encodeURIComponent(artist || "")}`).then((x) => x.json());
    coverCache[k] = r.cover_url ? absUrl(r.cover_url) : "";
    return coverCache[k];
  } catch (e) {
    coverCache[k] = "";
    return "";
  }
}

let hoverPrefetchTimer = null;
function onTrackHover(i) {
  clearTimeout(hoverPrefetchTimer);
  hoverPrefetchTimer = setTimeout(() => {
    const t = QUEUE[i];
    if (t) prefetchTracks([t]);
  }, 380);
}

function _renderTrackRowHtml(t, i) {
  const srcBadge = t.source === "SC"
    ? '<span class="src-badge sc">SC</span>'
    : (t.source === "YT" ? '<span class="src-badge yt">YT</span>' : "");
  const offBadge = CACHED_KEYS.has(trackCacheKey(t)) ? '<span class="src-badge off" title="В офлайн-кэше ПК (старт 0.01с)">⚡</span>' : "";
  return `
    <div class="track-row" id="tr-${i}" onclick="playIdx(${i})" onmouseenter="onTrackHover(${i})">
      <div class="tr-num">${i + 1}</div>
      <img id="tr-cov-${i}" class="tr-cov" src="${t.thumbnail || DEFAULT_COV}" loading="lazy" alt="" />
      <div class="tr-info">
        <div class="tr-title"><span>${escHtml(t.title)}</span>${srcBadge}${offBadge}</div>
        <div class="tr-art">${escHtml(t.artist || "")}</div>
      </div>
      <div class="tr-dur">${escHtml(t.duration || "")}</div>
      <div class="tr-acts">
        <button class="ghost-ico sm ${isFav(t) ? "fav-on" : ""}" onclick="event.stopPropagation();quickFav(${i})" title="В любимые">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="${isFav(t) ? "#F43F5E" : "none"}" stroke="currentColor" stroke-width="2"><path d="M12 21s-7-4.5-9.2-8.7C1 8.8 3.2 5 6.8 5c2.1 0 3.7 1.1 5.2 2.8C13.5 6.1 15.1 5 17.2 5 20.8 5 23 8.8 21.2 12.3 19 16.5 12 21 12 21z"/></svg>
        </button>
        <button class="ghost-ico sm" onclick="event.stopPropagation();openAddToPlModal(QUEUE[${i}])" title="В плейлист">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M12 5v14M5 12h14"/></svg>
        </button>
        ${ACTIVE_USER_PLAYLIST ? `<button class="ghost-ico sm" onclick="event.stopPropagation();removeTrackFromCurrentPl(${i})" title="Удалить из плейлиста">✕</button>` : ""}
      </div>
    </div>`;
}

function showTrackList(title, sub, tracks, feedId = "", userPlaylistName = "") {
  nav("list");
  ACTIVE_USER_PLAYLIST = userPlaylistName || "";
  const pm = document.getElementById("plManageBtns");
  if (pm) pm.classList.toggle("hide", !ACTIVE_USER_PLAYLIST);
  document.getElementById("listTitle").textContent = title;
  document.getElementById("listSub").textContent = sub;
  FEED_ID = feedId || "";
  FEED_PAGE = 0;
  FEED_LOADING = false;
  FEED_EXHAUSTED = false;
  FEED_KEYS = new Set();
  document.getElementById("listLoader").classList.add("hide");

  QUEUE = [];
  for (const t of tracks) {
    const k = `${(t.artist || "").toLowerCase()}::${(t.title || "").toLowerCase()}`;
    if (FEED_KEYS.has(k)) continue;
    FEED_KEYS.add(k);
    QUEUE.push({
      ...t,
      thumbnail: t.thumbnail ? absUrl(t.thumbnail) : "",
      search_query: t.search_query || `${t.artist || ""} - ${t.title || ""}`.trim(),
    });
  }
  const el = document.getElementById("listTracks");
  if (!QUEUE.length) {
    el.innerHTML = '<div class="muted" style="padding:18px">Список пуст</div>';
    return;
  }
  el.innerHTML = QUEUE.map((t, i) => _renderTrackRowHtml(t, i)).join("");

  // Фоново прогреваем первые треки списка на сервере
  prefetchTracks(QUEUE.slice(0, 2));

  // Автоподгрузка недостающих обложек
  const miss = QUEUE.map((t, i) => ({ t, i })).filter((x) => !x.t.thumbnail).slice(0, 32);
  if (miss.length) {
    (async () => {
      for (let p = 0; p < miss.length; p += 4) {
        await Promise.all(miss.slice(p, p + 4).map(async ({ t, i }) => {
          const u = await fetchTrackCover(t.title, t.artist);
          if (!u) return;
          t.thumbnail = u;
          const img = document.getElementById("tr-cov-" + i);
          if (img) img.src = u;
        }));
      }
    })();
  }
}

async function loadMoreFeedTracks() {
  if (!FEED_ID || FEED_LOADING || FEED_EXHAUSTED) return;
  if (document.getElementById("view-list").classList.contains("hide")) return;
  FEED_LOADING = true;
  FEED_PAGE += 1;
  const loader = document.getElementById("listLoader");
  loader.classList.remove("hide");
  try {
    const r = await fetch(`${API}/api/feed/more?chart_id=${encodeURIComponent(FEED_ID)}&page=${FEED_PAGE}`, { headers: hdrs() }).then((x) => x.json()).catch(() => ({ tracks: [] }));
    const fresh = [];
    for (const t of (r.tracks || [])) {
      const k = `${(t.artist || "").toLowerCase()}::${(t.title || "").toLowerCase()}`;
      if (!t.title || FEED_KEYS.has(k)) continue;
      FEED_KEYS.add(k);
      fresh.push({
        ...t,
        thumbnail: t.thumbnail ? absUrl(t.thumbnail) : "",
        search_query: t.search_query || `${t.artist || ""} - ${t.title || ""}`.trim(),
      });
    }
    if (!fresh.length) {
      if (FEED_PAGE >= 20) FEED_EXHAUSTED = true;
    } else {
      const startIdx = QUEUE.length;
      QUEUE.push(...fresh);
      const el = document.getElementById("listTracks");
      el.insertAdjacentHTML("beforeend", fresh.map((t, j) => _renderTrackRowHtml(t, startIdx + j)).join(""));
      document.getElementById("listSub").textContent = `${QUEUE.length} треков · листайте вниз для продолжения`;
    }
  } finally {
    FEED_LOADING = false;
    loader.classList.add("hide");
  }
}

document.getElementById("mainScroll").addEventListener("scroll", (e) => {
  const sc = e.target;
  if (sc.scrollHeight - sc.scrollTop - sc.clientHeight < 480) {
    loadMoreFeedTracks();
  }
});

async function openChart(cid, title) {
  nav("list");
  document.getElementById("listTitle").textContent = title;
  document.getElementById("listSub").textContent = "Загрузка чарта...";
  document.getElementById("listTracks").innerHTML = "";
  const d = await fetch(API + "/api/charts/" + cid).then((r) => r.json()).catch(() => ({ tracks: [] }));
  showTrackList(title, `${(d.tracks || []).length} треков · листайте вниз для продолжения`, d.tracks || [], cid);
}
async function openForYou() {
  if (!TOKEN) { openChart("ru_chart", "Топ России (войдите для Моей Волны)"); return; }
  nav("list");
  document.getElementById("listTitle").textContent = "Моя Волна · Для тебя";
  document.getElementById("listSub").textContent = "Подбираем треки по вкусу...";
  document.getElementById("listTracks").innerHTML = "";
  const d = await fetch(API + "/api/recommendations", { headers: hdrs() }).then((r) => r.json()).catch(() => ({ tracks: [] }));
  showTrackList("Моя Волна · Для тебя", d.subtitle || "Персональный бесконечный микс", d.tracks || [], "for_you");
}
function playAllCurrent() {
  if (QUEUE.length) playIdx(0);
}

// Живой поиск в шапке + история последних 5 поисков
function getSearchHistory() {
  try { return JSON.parse(localStorage.getItem("sunclo2_search_hist") || "[]").slice(0, 5); }
  catch (e) { return []; }
}
function saveSearchHistory(q) {
  q = (q || "").trim();
  if (!q) return;
  let arr = getSearchHistory().filter((x) => x.toLowerCase() !== q.toLowerCase());
  arr.unshift(q);
  localStorage.setItem("sunclo2_search_hist", JSON.stringify(arr.slice(0, 5)));
}
function removeSearchHistory(q) {
  const arr = getSearchHistory().filter((x) => x !== q);
  localStorage.setItem("sunclo2_search_hist", JSON.stringify(arr));
  showSearchHistory();
}
function hideSearchHistory() {
  const drop = document.getElementById("searchHistDrop");
  if (drop) drop.classList.add("hide");
}
function showSearchHistory() {
  const drop = document.getElementById("searchHistDrop");
  if (!drop) return;
  const arr = getSearchHistory();
  if (!arr.length) { drop.classList.add("hide"); return; }
  drop.innerHTML = '<div class="sh-hdr">Недавние поиски</div>' + arr.map((q) => {
    const esc = q.replace(/\\/g, "\\\\").replace(/'/g, "\\'");
    return `<div class="sh-item" onmousedown="event.preventDefault();runGlobalSearch('${esc}')">
      <span>${escHtml(q)}</span>
      <button class="sh-del" onmousedown="event.preventDefault();event.stopPropagation();removeSearchHistory('${esc}')">✕</button>
    </div>`;
  }).join("");
  drop.classList.remove("hide");
}
async function runGlobalSearch(q) {
  q = (q || "").trim();
  if (!q) return;
  const inp = document.getElementById("globalSearch");
  if (inp) inp.value = q;
  hideSearchHistory();
  saveSearchHistory(q);
  nav("list");
  if (/^https?:\/\//i.test(q)) {
    document.getElementById("listTitle").textContent = "Аудио по ссылке";
    document.getElementById("listSub").textContent = "Ищем аудиофайлы на странице...";
    document.getElementById("listTracks").innerHTML = "";
    const d = await fetch(API + "/api/extract_url?url=" + encodeURIComponent(q)).then((r) => r.json()).catch(() => ({ tracks: [] }));
    const trs = d.tracks || [];
    showTrackList(d.page_title || d.host || "Аудио по ссылке", `Найдено аудиофайлов: ${trs.length}`, trs, "url_extract");
    if (!trs.length) toast("На этой странице не найдено прямых аудиофайлов");
    return;
  }
  document.getElementById("listTitle").textContent = `Поиск: ${q}`;
  document.getElementById("listSub").textContent = "Ищем треки в Deezer, SoundCloud и YouTube...";
  document.getElementById("listTracks").innerHTML = "";
  const d = await fetch(API + "/api/charts/" + encodeURIComponent(q)).then((r) => r.json()).catch(() => ({ tracks: [] }));
  const corr = d.corrected_query ? `Исправлено на «${d.corrected_query}» · ` : "";
  showTrackList(`Поиск: ${d.corrected_query || q}`, `${corr}Найдено: ${(d.tracks || []).length} · листайте вниз`, d.tracks || [], d.chart_id || q);
}
document.getElementById("globalSearch").addEventListener("keydown", (e) => {
  if (e.key === "Escape") { hideSearchHistory(); return; }
  if (e.key !== "Enter") return;
  runGlobalSearch(e.target.value);
});
document.addEventListener("click", (e) => {
  if (!e.target.closest(".search-bar")) hideSearchHistory();
});

// --- МГНОВЕННЫЙ ПОТОКОВЫЙ ДВИЖОК + ОФЛАЙН-КЭШ НА ДИСКЕ ПК (0.01с) ---
let CACHE_PORT = 0;
let CACHED_TRACKS = [];
let CACHED_KEYS = new Set();
let CACHE_TOTAL_BYTES = 0;
const CACHE_IN_FLIGHT = new Set();

function trackCacheKey(t) {
  const raw = `${(t.artist || "").trim().toLowerCase()}::${(t.title || "").trim().toLowerCase()}`;
  let h1 = 0x811c9dc5, h2 = 0x9e3779b9;
  for (let i = 0; i < raw.length; i++) {
    const ch = raw.charCodeAt(i);
    h1 = Math.imul(h1 ^ ch, 0x01000193) >>> 0;
    h2 = Math.imul(h2 ^ ch, 0x85ebca6b) >>> 0;
  }
  return "tr_" + h1.toString(16).padStart(8, "0") + h2.toString(16).padStart(8, "0");
}

async function refreshTrackCacheInfo() {
  try {
    const info = await tauriInvoke("cache_get_info");
    if (info && info.port) {
      CACHE_PORT = info.port;
      CACHED_TRACKS = Array.isArray(info.tracks) ? info.tracks : [];
      CACHED_KEYS = new Set(CACHED_TRACKS.map((x) => x.key));
      CACHE_TOTAL_BYTES = Number(info.total_bytes || 0);
      renderSidebar();
      const lbl = document.getElementById("cacheStatsLbl");
      if (lbl) lbl.textContent = `Офлайн-кэш ПК: ${CACHED_TRACKS.length} треков · ${(CACHE_TOTAL_BYTES / 1048576).toFixed(1)} МБ`;
    }
  } catch (e) {}
}

function openOfflineCache() {
  const trs = CACHED_TRACKS.map((x) => ({
    title: x.title,
    artist: x.artist || "",
    thumbnail: x.cover_url ? absUrl(x.cover_url) : "",
    search_query: `${x.artist || ""} - ${x.title || ""}`,
  }));
  showTrackList("Офлайн-кэш ПК", `${trs.length} треков · мгновенный запуск за 0.01с даже без интернета`, trs);
}

async function clearLocalTrackCache() {
  await tauriInvoke("cache_clear");
  CACHED_TRACKS = [];
  CACHED_KEYS.clear();
  CACHE_TOTAL_BYTES = 0;
  await refreshTrackCacheInfo();
  toast("Офлайн-кэш ПК очищен");
}

function backgroundCacheTrack(t, remoteUrl) {
  if (!CACHE_PORT || !t || !t.title) return;
  const key = trackCacheKey(t);
  if (CACHED_KEYS.has(key) || CACHE_IN_FLIGHT.has(key)) return;
  CACHE_IN_FLIGHT.add(key);
  setTimeout(async () => {
    try {
      const resp = await fetch(remoteUrl);
      if (!resp.ok) return;
      const ct = (resp.headers.get("content-type") || "audio/mp4").toLowerCase();
      const ext = ct.includes("mpeg") ? "mp3" : (ct.includes("webm") ? "webm" : (ct.includes("ogg") ? "ogg" : "m4a"));
      const blob = await resp.blob();
      if (blob.size < 40000) return;
      const put = await fetch(`http://127.0.0.1:${CACHE_PORT}/put/${key}?ext=${ext}`, {
        method: "POST",
        body: blob,
      });
      if (put.ok) {
        await tauriInvoke("cache_record_meta", {
          key,
          title: t.title || "",
          artist: t.artist || "",
          coverUrl: t.thumbnail || "",
          ext,
          mime: ct,
          size: blob.size,
        });
        await refreshTrackCacheInfo();
      }
    } catch (e) {
    } finally {
      CACHE_IN_FLIGHT.delete(key);
    }
  }, 1200);
}

function remoteStreamUrlFor(t) {
  const q = encodeURIComponent(t.search_query || `${t.artist || ""} - ${t.title || ""}`);
  return `${API}/api/audio/stream?q=${q}&title=${encodeURIComponent(t.title || "")}&artist=${encodeURIComponent(t.artist || "")}`;
}

function streamUrlFor(t) {
  if (t && t.stream_url) return t.stream_url;
  if (CACHE_PORT && t && t.title) {
    const key = trackCacheKey(t);
    if (CACHED_KEYS.has(key)) {
      return `http://127.0.0.1:${CACHE_PORT}/track/${key}`;
    }
  }
  return remoteStreamUrlFor(t);
}

function prefetchTracks(list) {
  const batch = [];
  for (const t of list) {
    if (!t || !t.title) continue;
    const key = `${(t.artist || "").toLowerCase()}||${(t.title || "").toLowerCase()}`;
    if (prefetchedKeys.has(key)) continue;
    prefetchedKeys.add(key);
    batch.push({ q: t.search_query || "", title: t.title || "", artist: t.artist || "" });
  }
  if (!batch.length) return;
  fetch(API + "/api/audio/prefetch", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ tracks: batch }),
  }).catch(() => {});
}

function preloadNextInQueue() {
  if (!QUEUE.length || CUR_IDX < 0) return;
  const next1 = QUEUE[(CUR_IDX + 1) % QUEUE.length];
  const next2 = QUEUE[(CUR_IDX + 2) % QUEUE.length];
  prefetchTracks([next1, next2].filter(Boolean));
  if (next1) {
    const u = streamUrlFor(next1);
    if (preloadedUrl !== u) {
      preloadedUrl = u;
      preloadAudio.src = u;
      preloadAudio.load();
    }
  }
}

function setPlayStateUI(playing) {
  document.getElementById("pbPlay").innerHTML = playing ? ICON_PAUSE : ICON_PLAY;
  const miniPlay = document.getElementById("miniPlayBtn");
  if (miniPlay) miniPlay.innerHTML = playing ? ICON_PAUSE : ICON_PLAY;
  const miniSt = document.getElementById("miniStatus");
  if (miniSt) {
    if (playing) miniSt.textContent = "● Воспроизводится";
    else if (CUR_TRACK && activeAudio.src) miniSt.textContent = "❚❚ На паузе";
    else miniSt.textContent = "Готов к воспроизведению";
  }
  document.body.classList.toggle("is-playing", !!playing);
  document.getElementById("playerBar").classList.toggle("is-playing", !!playing);
  if (playing && typeof applyAudioFxToElements === "function") applyAudioFxToElements();
  const ms = document.getElementById("miniShell");
  if (ms) ms.classList.toggle("is-playing", !!playing);
  const hs = document.getElementById("hudShell");
  if (hs) hs.classList.toggle("is-playing", !!playing);
}

function attachAudioEvents(aud) {
  aud.onended = () => {
    flushListenStats();
    if (REPEAT) { aud.currentTime = 0; aud.play().catch(() => {}); }
    else playStep(1);
  };
  aud.ontimeupdate = () => {
    if (aud !== activeAudio) return;
    if (aud.duration > 0) {
      const cur = aud.currentTime;
      if (!SEEK_DRAGGING) {
        const v = Math.round((cur / aud.duration) * 1000);
        const sEl = document.getElementById("pbSeek");
        sEl.value = v;
        sEl.style.setProperty("--val", (v / 10) + "%");
        const msEl = document.getElementById("miniSeek");
        if (msEl) {
          msEl.value = v;
          msEl.style.setProperty("--val", (v / 10) + "%");
        }
      }
      const curStr = fmtTime(cur);
      const durStr = fmtTime(aud.duration);
      document.getElementById("pbCur").textContent = curStr;
      document.getElementById("pbDur").textContent = durStr;
      const mc = document.getElementById("miniCur");
      const md = document.getElementById("miniDur");
      if (mc) mc.textContent = curStr;
      if (md) md.textContent = durStr;
      const ht = document.getElementById("hudTime");
      if (ht) ht.textContent = `${curStr} / ${durStr}`;
      updateActiveLyric(cur);
      syncDiscordRpc(false);
      if (!aud.paused) {
        const now = performance.now() / 1000;
        if (LAST_TICK > 0 && now - LAST_TICK < 4) {
          UNSYNCED_SECS += (now - LAST_TICK);
          if (UNSYNCED_SECS >= 15) flushListenStats();
        }
        LAST_TICK = now;
      } else {
        LAST_TICK = 0;
      }
    }
  };
}
attachAudioEvents(activeAudio);
attachAudioEvents(preloadAudio);

function playIdx(i) {
  if (i < 0 || i >= QUEUE.length) return;
  flushListenStats();
  CUR_IDX = i;
  const t = QUEUE[i];
  CUR_TRACK = t;
  LAST_TICK = 0;

  document.querySelectorAll(".track-row").forEach((el, idx) => el.classList.toggle("playing", idx === i));
  const cov = t.thumbnail || DEFAULT_COV;
  const pbCov = document.getElementById("pbCov");
  pbCov.src = cov;
  pbCov.classList.remove("hide");
  document.getElementById("pbCovPh").classList.add("hide");
  document.getElementById("pbTitle").textContent = t.title || "Трек";
  document.getElementById("pbArt").textContent = (t.artist || "Sunclo") + " · Буферизация...";
  document.getElementById("drCov").src = cov;
  document.getElementById("drTitle").textContent = t.title || "Трек";
  document.getElementById("drArt").innerHTML = renderArtistLinksHtml(t.artist || "Sunclo", true);
  syncCompactTrackUI(t, cov);
  recordHistory(t);
  updateFavBtn();
  loadLyrics(t);

  const url = streamUrlFor(t);

  // Если следующий трек уже предзагружен в preloadAudio — МГНОВЕННО меняем их местами (0 мс!)
  if (preloadedUrl === url && preloadAudio.readyState >= 2) {
    activeAudio.pause();
    const tmp = activeAudio;
    activeAudio = preloadAudio;
    preloadAudio = tmp;
    preloadedUrl = "";
    activeAudio.currentTime = 0;
  } else {
    activeAudio.src = url;
  }

  const vol = Number(document.getElementById("volSlider").value) / 100;
  activeAudio.volume = vol;

  activeAudio.play().then(() => {
    document.getElementById("pbArt").innerHTML = renderArtistLinksHtml(t.artist || "Sunclo", false);
    setPlayStateUI(true);
    if (EQ_GAINS.some((g) => g !== 0)) ensureEqConnected();
    if (DRAWER_TAB === "queue") renderQueueDrawer();
    if (!url.startsWith("http://127.0.0.1:")) backgroundCacheTrack(t, url);
    syncSecondaryMusic(url, 0, true);
    syncDiscordRpc(true);
    preloadNextInQueue();
    if ("mediaSession" in navigator) {
      navigator.mediaSession.metadata = new MediaMetadata({
        title: t.title || "Sunclo",
        artist: t.artist || "",
        artwork: [{ src: cov, sizes: "512x512", type: "image/jpeg" }],
      });
      navigator.mediaSession.setActionHandler("previoustrack", () => playStep(-1));
      navigator.mediaSession.setActionHandler("nexttrack", () => playStep(1));
    }
  }).catch(() => {
    document.getElementById("pbArt").textContent = "Ошибка загрузки трека";
    setPlayStateUI(false);
  });
}

function togglePlay() {
  if (!activeAudio.src) { if (QUEUE.length) playIdx(0); return; }
  if (activeAudio.paused) {
    activeAudio.play().catch(() => {});
    if (secMusicAudio && SEC_DEVICE_ID) {
      secMusicAudio.currentTime = activeAudio.currentTime;
      secMusicAudio.play().catch(() => {});
    }
    setPlayStateUI(true);
    syncDiscordRpc(true);
  } else {
    activeAudio.pause();
    if (secMusicAudio) secMusicAudio.pause();
    setPlayStateUI(false);
    syncDiscordRpc(true);
  }
}
function playStep(dir) {
  if (!QUEUE.length) return;
  if (SHUFFLE && QUEUE.length > 1) {
    let nxt = CUR_IDX;
    while (nxt === CUR_IDX) nxt = Math.floor(Math.random() * QUEUE.length);
    playIdx(nxt);
  } else {
    playIdx((CUR_IDX + dir + QUEUE.length) % QUEUE.length);
  }
}
function toggleShuffle() {
  SHUFFLE = !SHUFFLE;
  document.getElementById("btnShuf").classList.toggle("on", SHUFFLE);
}
function toggleRepeat() {
  REPEAT = !REPEAT;
  document.getElementById("btnRep").classList.toggle("on", REPEAT);
}
function toggleMute() {
  activeAudio.muted = !activeAudio.muted;
  preloadAudio.muted = activeAudio.muted;
  document.getElementById("btnMute").classList.toggle("on", activeAudio.muted);
}

const seekEl = document.getElementById("pbSeek");
seekEl.addEventListener("input", () => {
  SEEK_DRAGGING = true;
  seekEl.style.setProperty("--val", (Number(seekEl.value) / 10) + "%");
});
seekEl.addEventListener("change", () => {
  SEEK_DRAGGING = false;
  if (activeAudio.duration > 0) {
    const pos = (Number(seekEl.value) / 1000) * activeAudio.duration;
    activeAudio.currentTime = pos;
    if (secMusicAudio && SEC_DEVICE_ID) secMusicAudio.currentTime = pos;
    syncDiscordRpc(true);
  }
});
const volEl = document.getElementById("volSlider");
volEl.style.setProperty("--val", volEl.value + "%");
if (document.getElementById("volPct")) document.getElementById("volPct").textContent = volEl.value + "%";
volEl.addEventListener("input", (e) => {
  const pct = Number(e.target.value);
  volEl.style.setProperty("--val", pct + "%");
  if (document.getElementById("volPct")) document.getElementById("volPct").textContent = pct + "%";
  const v = pct / 100;
  activeAudio.volume = v;
  preloadAudio.volume = v;
  if (secMusicAudio) secMusicAudio.volume = v;
});

// --- Статистика (через атомарный /api/stats/ping) ---
function flushListenStats() {
  if (!TOKEN || !CUR_TRACK || UNSYNCED_SECS <= 0) return;
  const sec = UNSYNCED_SECS;
  UNSYNCED_SECS = 0;
  fetch(API + "/api/stats/ping", {
    method: "POST", headers: hdrs(),
    body: JSON.stringify({
      seconds: sec,
      title: (CUR_TRACK.title || "").trim(),
      artist: (CUR_TRACK.artist || "").trim(),
      cover_url: CUR_TRACK.thumbnail || "",
    }),
  }).catch(() => {});
}

// --- Живое караоке LRC в правой выдвижной панели ---
function parseLrc(synced) {
  if (!synced) return [];
  const out = [];
  for (const raw of synced.split(/\r?\n/)) {
    const m = raw.match(/^\[(\d+):(\d+(?:\.\d+)?)\]\s*(.*)$/);
    if (!m) continue;
    const time = parseInt(m[1], 10) * 60 + parseFloat(m[2]);
    const text = (m[3] || "").trim();
    if (text) out.push({ time, text });
  }
  out.sort((a, b) => a.time - b.time);
  return out;
}
function seekSec(sec) {
  if (activeAudio.duration > 0) {
    activeAudio.currentTime = Math.max(0, Math.min(activeAudio.duration - 0.5, sec));
    if (activeAudio.paused) { activeAudio.play().catch(() => {}); setPlayStateUI(true); }
  }
}
function seekLyric(sec) {
  // Отматываем на 0.6с заранее (с учётом LRC_OFFSET), чтобы начало строки вокала не обрезалось
  seekSec(Math.max(0, sec - LRC_OFFSET - 0.6));
}
let LRC_OFFSET = 0.0;
function shiftLyricsOffset(delta) {
  LRC_OFFSET = Math.max(-10, Math.min(10, Math.round((LRC_OFFSET + delta) * 10) / 10));
  const lbl = document.getElementById("zenSyncLbl");
  if (lbl) lbl.textContent = (LRC_OFFSET > 0 ? "+" : "") + LRC_OFFSET.toFixed(1) + " s";
  ACTIVE_LRC_IDX = -1;
  updateActiveLyric(activeAudio.currentTime || 0);
}
function syncZenTrackUI() {
  const cov = document.getElementById("drCov")?.src || document.getElementById("pbCov")?.src || DEFAULT_COV;
  const title = CUR_TRACK?.title || document.getElementById("pbTitle")?.textContent || "Выберите трек";
  const zBg = document.getElementById("zenBgImg");
  const zCov = document.getElementById("zenCov");
  const zTitle = document.getElementById("zenTitle");
  const zArt = document.getElementById("zenArt");
  if (zBg) zBg.src = cov;
  if (zCov) zCov.src = cov;
  if (zTitle) zTitle.textContent = title;
  if (zArt) {
    if (CUR_TRACK?.artist && typeof renderArtistLinksHtml === "function") {
      zArt.innerHTML = renderArtistLinksHtml(CUR_TRACK.artist, false);
    } else {
      zArt.textContent = CUR_TRACK?.artist || "Sunclo";
    }
  }
  const zFav = document.getElementById("zenFavBtn");
  const pbFav = document.getElementById("pbFavBtn");
  if (zFav && pbFav) zFav.classList.toggle("fav-on", pbFav.classList.contains("fav-on"));
  const zPlay = document.getElementById("zenPlay");
  if (zPlay) zPlay.innerHTML = (!activeAudio.paused && activeAudio.src) ? ICON_PAUSE : ICON_PLAY;
  const zShuf = document.getElementById("zenShuf");
  const zRep = document.getElementById("zenRep");
  if (zShuf) zShuf.classList.toggle("on", !!SHUFFLE);
  if (zRep) zRep.classList.toggle("on", !!REPEAT);
}
function toggleZenMode(force) {
  const el = document.getElementById("zenOverlay");
  if (!el) return;
  const open = typeof force === "boolean" ? force : !el.classList.contains("open");
  el.classList.toggle("open", open);
  if (open) {
    syncZenTrackUI();
    ACTIVE_LRC_IDX = -1;
    updateActiveLyric(activeAudio.currentTime || 0);
  }
}

function updateActiveLyric(cur) {
  if (!LRC_LINES.length) return;
  let idx = -1;
  for (let i = 0; i < LRC_LINES.length; i++) {
    if (LRC_LINES[i].time <= cur + 0.70 + LRC_OFFSET) idx = i;
    else break;
  }
  if (idx === ACTIVE_LRC_IDX) return;
  ACTIVE_LRC_IDX = idx;
  const box = document.getElementById("drLyrics");
  const nodes = box.querySelectorAll(".lrc-line");
  nodes.forEach((n, i) => {
    n.classList.toggle("active", i === idx);
    n.classList.toggle("past", i < idx);
  });
  if (idx >= 0 && nodes[idx] && document.getElementById("trackDrawer").classList.contains("open")) {
    nodes[idx].scrollIntoView({ behavior: "smooth", block: "center" });
  }
  const zBox = document.getElementById("zenLyrics");
  if (zBox) {
    const zNodes = zBox.querySelectorAll(".zen-lrc-line");
    zNodes.forEach((n, i) => {
      n.classList.toggle("active", i === idx);
      n.classList.toggle("past", i < idx);
    });
    if (idx >= 0 && zNodes[idx] && document.getElementById("zenOverlay")?.classList.contains("open")) {
      zNodes[idx].scrollIntoView({ behavior: "smooth", block: "center" });
    }
  }
  const hudL = document.getElementById("hudLyric");
  if (hudL) hudL.textContent = idx >= 0 && LRC_LINES[idx] ? LRC_LINES[idx].text : "";
}
async function loadLyrics(t) {
  const el = document.getElementById("drLyrics");
  const zEl = document.getElementById("zenLyrics");
  const badge = document.getElementById("drLrcBadge");
  LRC_LINES = []; ACTIVE_LRC_IDX = -1; LRC_OFFSET = 0.0;
  const sl = document.getElementById("zenSyncLbl"); if (sl) sl.textContent = "0.0 s";
  syncZenTrackUI();
  badge.textContent = "";
  el.innerHTML = '<div class="lrc-plain" style="color:var(--mut)">Ищем текст песни...</div>';
  if (zEl) zEl.innerHTML = '<div class="zen-lrc-plain" style="opacity:.6">Ищем текст песни...</div>';
  try {
    const r = await fetch(`${API}/api/lyrics?title=${encodeURIComponent(t.title || "")}&artist=${encodeURIComponent(t.artist || "")}`).then((x) => x.json());
    const parsed = parseLrc(r.synced || "");
    if (parsed.length) {
      LRC_LINES = parsed;
      badge.textContent = "Караоке · LRC";
      el.innerHTML = parsed.map((ln) => `<div class="lrc-line" onclick="seekLyric(${ln.time})">${escHtml(ln.text)}</div>`).join("");
      if (zEl) zEl.innerHTML = parsed.map((ln) => `<div class="zen-lrc-line" onclick="seekLyric(${ln.time})">${escHtml(ln.text)}</div>`).join("");
      updateActiveLyric(activeAudio.currentTime || 0);
    } else if (r.plain) {
      el.innerHTML = `<div class="lrc-plain">${escHtml(r.plain)}</div>`;
      if (zEl) zEl.innerHTML = `<div class="zen-lrc-plain">${escHtml(r.plain)}</div>`;
    } else {
      el.innerHTML = '<div class="lrc-plain" style="color:var(--mut)">Текст для этого трека не найден.</div>';
      if (zEl) zEl.innerHTML = '<div class="zen-lrc-plain" style="opacity:.6">Текст для этого трека не найден.</div>';
    }
  } catch (e) {
    el.innerHTML = '<div class="lrc-plain" style="color:var(--mut)">Не удалось загрузить текст.</div>';
    if (zEl) zEl.innerHTML = '<div class="zen-lrc-plain" style="opacity:.6">Не удалось загрузить текст.</div>';
  }
}

// --- Избранное и добавление в плейлист ---
function isFav(t) {
  if (!t) return false;
  const pads = Array.isArray(SYNC_PAYLOAD.pads) ? SYNC_PAYLOAD.pads : [];
  const tn = (t.title || "").toLowerCase(), an = (t.artist || "").toLowerCase();
  return pads.some((p) => p.favorite && (p.name || "").toLowerCase() === tn && (p.artist || "").toLowerCase() === an);
}
function updateFavBtn() {
  const b = document.getElementById("pbFavBtn");
  const f = isFav(CUR_TRACK);
  b.classList.toggle("fav-on", f);
  b.innerHTML = `<svg width="19" height="19" viewBox="0 0 24 24" fill="${f ? "#F43F5E" : "none"}" stroke="currentColor" stroke-width="2"><path d="M12 21s-7-4.5-9.2-8.7C1 8.8 3.2 5 6.8 5c2.1 0 3.7 1.1 5.2 2.8C13.5 6.1 15.1 5 17.2 5 20.8 5 23 8.8 21.2 12.3 19 16.5 12 21 12 21z"/></svg>`;
  const mb = document.getElementById("miniFavBtn");
  if (mb) {
    mb.classList.toggle("fav-on", f);
    mb.innerHTML = `<svg width="15" height="15" viewBox="0 0 24 24" fill="${f ? "#F59E0B" : "none"}" stroke="currentColor" stroke-width="2"><polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/></svg>`;
  }
}
async function toggleFavTrack(t) {
  if (!t) return;
  if (!TOKEN) { onUserClick(); return; }
  await fetchSyncState();
  SYNC_PAYLOAD.pads = Array.isArray(SYNC_PAYLOAD.pads) ? SYNC_PAYLOAD.pads : [];
  const tn = (t.title || "").trim(), an = (t.artist || "").trim();
  let pad = SYNC_PAYLOAD.pads.find((p) => (p.name || "").toLowerCase() === tn.toLowerCase() && (p.artist || "").toLowerCase() === an.toLowerCase());
  if (!pad) {
    pad = { name: tn, artist: an, cover_url: t.thumbnail || "", favorite: true, playlists: [] };
    SYNC_PAYLOAD.pads.push(pad);
  } else {
    pad.favorite = !pad.favorite;
  }
  updateFavBtn();
  renderSidebar();
  await pushSyncState();
  toast(pad.favorite ? "Добавлено в Любимые" : "Убрано из Любимых");
}
const toggleCurrentFav = () => toggleFavTrack(CUR_TRACK);
const quickFav = (i) => toggleFavTrack(QUEUE[i]);

let PICK_TRACK = null;
async function openAddToPlModal(tr) {
  PICK_TRACK = tr || CUR_TRACK;
  if (!PICK_TRACK) return;
  if (!TOKEN) { onUserClick(); return; }
  await fetchSyncState();
  const pls = Array.isArray(SYNC_PAYLOAD.playlists) ? SYNC_PAYLOAD.playlists : [];
  const list = document.getElementById("plPickList");
  if (!pls.length) {
    list.innerHTML = '<div class="muted" style="text-align:center;margin-bottom:8px">Нет личных плейлистов</div><button class="btn primary" onclick="closeModal(\'plPickModal\');createPlaylist()">+ Создать плейлист</button>';
  } else {
    list.innerHTML = pls.map((nm) => {
      const esc = nm.replace(/\\/g, "\\\\").replace(/'/g, "\\'");
      return `<button class="btn sec" style="text-align:left" onclick="addToPl('${esc}')">${escHtml(nm)}</button>`;
    }).join("");
  }
  document.getElementById("plPickModal").classList.remove("hide");
}
async function addToPl(plName) {
  if (!PICK_TRACK || !TOKEN) return;
  SYNC_PAYLOAD.pads = Array.isArray(SYNC_PAYLOAD.pads) ? SYNC_PAYLOAD.pads : [];
  const tn = (PICK_TRACK.title || "").trim(), an = (PICK_TRACK.artist || "").trim();
  let pad = SYNC_PAYLOAD.pads.find((p) => (p.name || "").toLowerCase() === tn.toLowerCase() && (p.artist || "").toLowerCase() === an.toLowerCase());
  if (!pad) {
    pad = { name: tn, artist: an, cover_url: PICK_TRACK.thumbnail || "", favorite: false, playlists: [plName] };
    SYNC_PAYLOAD.pads.push(pad);
  } else {
    pad.playlists = Array.isArray(pad.playlists) ? pad.playlists : [];
    if (!pad.playlists.includes(plName)) pad.playlists.push(plName);
  }
  closeModal("plPickModal");
  renderSidebar();
  await pushSyncState();
  toast(`Добавлено в «${plName}»`);
}

// --- Профиль и Статистика ---
function sumDaily(daily, days) {
  if (!daily) return 0;
  const now = new Date();
  const localToday = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
  const utcToday = now.toISOString().slice(0, 10);
  if (days === 1) {
    if (localToday === utcToday) return Number(daily[localToday] || 0);
    return Number(daily[localToday] || 0) + Number(daily[utcToday] || 0);
  }
  let total = 0;
  for (const [k, v] of Object.entries(daily)) {
    const val = Number(v || 0);
    if (!days) { total += val; continue; }
    const diff = (now - new Date(k + "T00:00:00")) / 86400000;
    if (diff >= -1.5 && diff < days + 0.5) total += val;
  }
  return total;
}
function openFavTrackAndDrawer(title, artist, cov) {
  playSingle(title, artist, cov);
  toggleDrawer(true);
}
async function openProfile() {
  nav("profile");
  const box = document.getElementById("profBody");
  box.innerHTML = '<div class="muted">Загрузка статистики...</div>';
  flushListenStats();
  await fetchSyncState();
  const st = SYNC_PAYLOAD.profile_stats || {};
  const daily = st.daily_seconds || {};
  const tracks = Object.values(st.all_tracks || {}).sort((a, b) => (b.seconds || 0) - (a.seconds || 0)).slice(0, 8);
  const arts = Object.values(st.all_artists || {}).sort((a, b) => (b.seconds || 0) - (a.seconds || 0)).slice(0, 5);
  const nick = st.nickname || NICK || USER || "Пользователь";
  const avInner = AVATAR_URL ? `<img src="${absUrl(AVATAR_URL)}" alt="">` : nick[0].toUpperCase();
  const favTr = tracks[0] || null;
  const favArt = arts[0] || null;
  const favTrTitleEsc = favTr ? (favTr.title || "").replace(/\\/g, "\\\\").replace(/'/g, "\\'") : "";
  const favTrArtEsc = favTr ? (favTr.artist || "").replace(/\\/g, "\\\\").replace(/'/g, "\\'") : "";
  const favTrCov = favTr && favTr.cover_url ? absUrl(favTr.cover_url) : "";
  const favArtEsc = favArt ? (favArt.name || "").replace(/\\/g, "\\\\").replace(/'/g, "\\'") : "";

  box.innerHTML = `
    <div class="prof-card">
      <div class="prof-av">${avInner}</div>
      <div>
        <div style="font-size:22px;font-weight:800">${escHtml(nick)}</div>
        <div class="muted">@${escHtml(USER)}</div>
        <label class="btn sec" style="display:inline-block;margin-top:10px;padding:7px 12px;font-size:12px">
          Сменить аватарку
          <input type="file" accept="image/*" style="display:none" onchange="uploadAvatar(this)">
        </label>
      </div>
    </div>
    <div class="stat-grid">
      <div class="stat-box"><div class="stat-v">${fmtMins(sumDaily(daily, 1))}</div><div class="stat-l">За день</div></div>
      <div class="stat-box"><div class="stat-v">${fmtMins(sumDaily(daily, 7))}</div><div class="stat-l">За неделю</div></div>
      <div class="stat-box"><div class="stat-v">${fmtMins(sumDaily(daily, 30))}</div><div class="stat-l">За месяц</div></div>
      <div class="stat-box"><div class="stat-v">${fmtMins(sumDaily(daily, 0))}</div><div class="stat-l">Всего</div></div>
      <div class="stat-box span2 ${favTr ? "clickable" : ""}" ${favTr ? `onclick="openFavTrackAndDrawer('${favTrTitleEsc}','${favTrArtEsc}','${favTrCov}')"` : ""}>
        <div class="fav-stat-row">
          <img id="favTrCov" class="fav-stat-cov" src="${favTrCov || DEFAULT_COV}" alt="" />
          <div style="min-width:0;flex:1">
            <div class="stat-v">${escHtml(favTr?.title || "—")}</div>
            <div class="stat-l">Любимый трек${favTr?.artist ? " · " + escHtml(favTr.artist) : ""}</div>
          </div>
        </div>
      </div>
      <div class="stat-box span2 ${favArt ? "clickable" : ""}" ${favArt ? `onclick="openArtistPage('${favArtEsc}')"` : ""}>
        <div class="stat-v">${escHtml(favArt?.name || "—")} ${favArt ? '<span style="color:var(--acc);font-size:15px">→</span>' : ""}</div>
        <div class="stat-l">Любимый исполнитель · открыть треки</div>
      </div>
    </div>
    <h3 class="sub-h">Топ треков</h3>
    <div class="track-list">
      ${tracks.map((t, i) => `
        <div class="track-row" onclick="openFavTrackAndDrawer('${(t.title || "").replace(/\\/g, "\\\\").replace(/'/g, "\\'")}','${(t.artist || "").replace(/\\/g, "\\\\").replace(/'/g, "\\'")}','${t.cover_url || ""}')">
          <div class="tr-num">${i + 1}</div>
          <img class="tr-cov" src="${t.cover_url ? absUrl(t.cover_url) : DEFAULT_COV}" alt="" />
          <div class="tr-info"><div class="tr-title">${escHtml(t.title)}</div><div class="tr-art">${escHtml(t.artist || "")} · ${fmtMins(t.seconds || 0)}</div></div>
        </div>`).join("") || '<div class="muted">Послушайте треки, чтобы появилась статистика.</div>'}
    </div>`;

  if (favTr && !favTrCov) {
    fetchTrackCover(favTr.title, favTr.artist).then((u) => {
      const img = document.getElementById("favTrCov");
      if (u && img) img.src = u;
    });
  }
}
function playSingle(title, artist, cov) {
  QUEUE = [{ title, artist, thumbnail: cov ? absUrl(cov) : "", search_query: `${artist} - ${title}` }];
  playIdx(0);
}
function uploadAvatar(inp) {
  const f = inp.files && inp.files[0];
  if (!f) return;
  const rd = new FileReader();
  rd.onload = async () => {
    const r = await fetch(API + "/api/account/avatar", { method: "POST", headers: hdrs(), body: JSON.stringify({ data_url: rd.result }) });
    const d = await r.json().catch(() => ({}));
    if (r.ok && d.avatar_url) { AVATAR_URL = d.avatar_url; updateUserUI(); openProfile(); toast("Аватарка обновлена"); }
  };
  rd.readAsDataURL(f);
}

// --- Друзья ---
async function openFriends() {
  nav("friends");
  if (!TOKEN) { document.getElementById("frMsg").textContent = "Войдите в аккаунт для доступа к друзьям"; return; }
  document.getElementById("frMsg").textContent = "";
  const [fr, sp] = await Promise.all([
    fetch(API + "/api/friends", { headers: hdrs() }).then((r) => r.json()).catch(() => ({})),
    fetch(API + "/api/shared-playlists", { headers: hdrs() }).then((r) => r.json()).catch(() => ({})),
  ]);
  const inc = fr.incoming || [];
  document.getElementById("frIncomingWrap").classList.toggle("hide", !inc.length);
  document.getElementById("frIncoming").innerHTML = inc.map((x) => `
    <div class="track-row">
      <img class="tr-cov" style="border-radius:50%" src="${API}/api/account/avatar/${encodeURIComponent(x.username)}" onerror="this.src='${DEFAULT_COV}'" alt="" />
      <div class="tr-info"><div class="tr-title">${escHtml(x.nickname || x.username)}</div><div class="tr-art">@${escHtml(x.username)}</div></div>
      <button class="btn primary" onclick="respFr(${x.id},true)">Принять</button>
      <button class="btn sec" onclick="respFr(${x.id},false)">✕</button>
    </div>`).join("");
  document.getElementById("frList").innerHTML = (fr.friends || []).map((x) => `
    <div class="track-row">
      <img class="tr-cov" style="border-radius:50%" src="${API}/api/account/avatar/${encodeURIComponent(x.username)}" onerror="this.src='${DEFAULT_COV}'" alt="" />
      <div class="tr-info"><div class="tr-title">${escHtml(x.nickname || x.username)}</div><div class="tr-art">@${escHtml(x.username)}</div></div>
    </div>`).join("") || '<div class="empty-box">Пока нет друзей.<br>Введите логин друга выше, чтобы отправить заявку.</div>';
  document.getElementById("frShared").innerHTML = (sp.playlists || []).map((p) => `
    <div class="track-row" onclick="openShared('${p.id}','${(p.name || "").replace(/'/g, "")}')">
      <div class="tr-info"><div class="tr-title">${escHtml(p.name)}</div><div class="tr-art">${p.track_count} треков · ${(p.members || []).map((m) => m.username).join(", ")}</div></div>
      <span class="muted">→</span>
    </div>`).join("") || '<div class="empty-box">Нет общих плейлистов.<br>Когда появятся общие плейлисты с друзьями, они будут здесь.</div>';
}
async function addFriend() {
  const u = document.getElementById("frInp").value.trim();
  if (!u) return;
  const r = await fetch(API + "/api/friends/request", { method: "POST", headers: hdrs(), body: JSON.stringify({ username: u }) });
  const d = await r.json().catch(() => ({}));
  document.getElementById("frMsg").textContent = d.message || d.detail || "Готово";
  openFriends();
}
async function respFr(id, acc) {
  await fetch(API + "/api/friends/respond", { method: "POST", headers: hdrs(), body: JSON.stringify({ requester_id: id, accept: acc }) });
  openFriends();
}

// ============================================================
// STAGE 2: Resizable Sidebar, 6 Themes, Soundboard + VB-Cable,
// Listening History, Discord RPC, Mini-Player & Game HUD
// ============================================================

// 1. Изменяемая ширина левой панели (Медиатека: по умолчанию 72px — только иконки!)
(function initSidebarResizer() {
  const sb = document.getElementById("sidebarEl");
  const res = document.getElementById("sbResizer");
  if (!sb || !res) return;
  function applySbWidth(w) {
    const clamped = Math.max(68, Math.min(380, w));
    sb.style.width = clamped + "px";
    sb.classList.toggle("compact", clamped <= 115);
  }
  const saved = Number(localStorage.getItem("sunclo2_sb_w_v2") || 0);
  applySbWidth(saved >= 68 && saved <= 380 ? saved : 72);

  let dragging = false;
  let pendingW = null;
  let rafId = 0;
  res.addEventListener("mousedown", (e) => {
    dragging = true;
    sb.classList.remove("smooth");
    document.body.classList.add("sb-dragging");
    res.classList.add("dragging");
    document.body.style.cursor = "col-resize";
    e.preventDefault();
  });
  window.addEventListener("mousemove", (e) => {
    if (!dragging) return;
    pendingW = e.clientX;
    if (!rafId) {
      rafId = requestAnimationFrame(() => {
        rafId = 0;
        if (pendingW !== null) applySbWidth(pendingW);
      });
    }
  });
  window.addEventListener("mouseup", () => {
    if (!dragging) return;
    dragging = false;
    pendingW = null;
    document.body.classList.remove("sb-dragging");
    res.classList.remove("dragging");
    document.body.style.cursor = "";
    sb.classList.add("smooth");
    const cur = parseInt(sb.style.width, 10) || 72;
    const snapped = cur < 115 ? 72 : cur;
    applySbWidth(snapped);
    localStorage.setItem("sunclo2_sb_w_v2", String(snapped));
  });
  res.addEventListener("dblclick", () => {
    sb.classList.add("smooth");
    const isComp = sb.classList.contains("compact");
    const next = isComp ? 236 : 72;
    applySbWidth(next);
    localStorage.setItem("sunclo2_sb_w_v2", String(next));
  });
})();

// 1b. Расширяемая высота вокала (караоке): кнопка ⤢ и перетаскиваемая ручка #drLrcGrip
function toggleLyricsExpand() {
  const panel = document.getElementById("drLyricsPanel");
  const top = document.getElementById("drTopInfo");
  if (!panel) return;
  const expanded = panel.classList.toggle("lrc-expanded");
  if (top) top.style.maxHeight = expanded ? "0px" : "360px";
  const btn = document.getElementById("drExpandBtn");
  if (btn) btn.textContent = expanded ? "⤡" : "⤢";
}
(function initLyricsHeightDrag() {
  const grip = document.getElementById("drLrcGrip");
  const top = document.getElementById("drTopInfo");
  const panel = document.getElementById("drLyricsPanel");
  if (!grip || !top || !panel) return;
  let dragging = false, startY = 0, startH = 300;
  grip.addEventListener("mousedown", (e) => {
    dragging = true;
    startY = e.clientY;
    startH = top.getBoundingClientRect().height;
    document.body.style.cursor = "ns-resize";
    e.preventDefault();
  });
  window.addEventListener("mousemove", (e) => {
    if (!dragging) return;
    const nh = Math.max(0, Math.min(360, startH + (e.clientY - startY)));
    top.style.maxHeight = nh + "px";
    panel.classList.toggle("lrc-expanded", nh < 28);
  });
  window.addEventListener("mouseup", () => {
    if (!dragging) return;
    dragging = false;
    document.body.style.cursor = "";
  });
  grip.addEventListener("dblclick", () => toggleLyricsExpand());
})();

// 2. Темы оформления (7 тем: новая чёрная Glass Noir + все 6 прежних)
const THEMES = [
  { id: "noir", name: "Glass Noir", sub: "Чёрное стекло, неон и винил", bg: "#050508", surf: "#12121A", acc: "#E2E8F0" },
  { id: "obsidian", name: "Obsidian Sky", sub: "Классический тёмный + неон", bg: "#090A0F", surf: "#161925", acc: "#38BDF8" },
  { id: "emerald", name: "Emerald Night", sub: "Глубокий графит + изумруд", bg: "#070B09", surf: "#13201A", acc: "#10B981" },
  { id: "amethyst", name: "Amethyst Velvet", sub: "Тёмный бархат + аметист", bg: "#090711", surf: "#1B1530", acc: "#A855F7" },
  { id: "crimson", name: "Crimson Noir", sub: "Ночной нуар + рубин", bg: "#0C070A", surf: "#22151D", acc: "#FB7185" },
  { id: "amber", name: "Solar Amber", sub: "Тёплый эспрессо + золото", bg: "#0C0A07", surf: "#221C13", acc: "#F59E0B" },
  { id: "oled", name: "Pure OLED", sub: "Чистый чёрный для OLED", bg: "#000000", surf: "#111117", acc: "#38BDF8" },
];
let CURRENT_THEME = localStorage.getItem("sunclo2_theme") || "noir";

function applyTheme(id, save = true) {
  const valid = THEMES.some((t) => t.id === id) ? id : "obsidian";
  CURRENT_THEME = valid;
  if (valid === "obsidian") document.documentElement.removeAttribute("data-theme");
  else document.documentElement.setAttribute("data-theme", valid);
  if (save) {
    localStorage.setItem("sunclo2_theme", valid);
    if (TOKEN) {
      SYNC_PAYLOAD.theme_id = valid;
      pushSyncState();
    }
  }
  renderThemes();
}

function renderThemes() {
  const grid = document.getElementById("themesGrid");
  if (!grid) return;
  grid.innerHTML = THEMES.map((t) => `
    <div class="theme-card ${CURRENT_THEME === t.id ? "active" : ""}" onclick="applyTheme('${t.id}', true)">
      <div class="theme-preview" style="background:linear-gradient(135deg, ${t.bg} 0%, ${t.surf} 65%, ${t.acc}33 100%)">
        <div class="theme-dots">
          <i style="background:${t.bg}"></i>
          <i style="background:${t.surf}"></i>
          <i style="background:${t.acc}"></i>
        </div>
        <span style="font-size:11px;font-weight:800;color:${t.acc}">${CURRENT_THEME === t.id ? "Активна" : "Выбрать"}</span>
      </div>
      <div>
        <div class="theme-name"><span>${t.name}</span></div>
        <div class="theme-sub">${t.sub}</div>
      </div>
    </div>`).join("");
}
applyTheme(CURRENT_THEME, false);

// 3. Саундборд / Локальные звуки + 2-й вывод (VB-Cable / Discord)
let LOCAL_PADS = [];
let ACTIVE_PAD_AUDIOS = [];
let BINDING_PAD_ID = null;
let SEC_DEVICE_ID = localStorage.getItem("sunclo2_sec_dev") || "";
let secMusicAudio = null;

function ensureSecMusicAudio() {
  if (!secMusicAudio) {
    secMusicAudio = new Audio();
    secMusicAudio.preload = "auto";
    secMusicAudio.volume = Number(document.getElementById("volSlider").value) / 100;
  }
  if (SEC_DEVICE_ID && typeof secMusicAudio.setSinkId === "function") {
    secMusicAudio.setSinkId(SEC_DEVICE_ID).catch(() => {});
  }
  return secMusicAudio;
}

function syncSecondaryMusic(url, posSec, shouldPlay) {
  if (!SEC_DEVICE_ID) {
    if (secMusicAudio) secMusicAudio.pause();
    return;
  }
  const a = ensureSecMusicAudio();
  if (url && a.src !== url) a.src = url;
  if (typeof posSec === "number") a.currentTime = posSec;
  if (shouldPlay) a.play().catch(() => {});
  else a.pause();
}

async function refreshAudioDevices() {
  const sel = document.getElementById("secDevSel");
  if (!sel) return;
  try {
    if (navigator.mediaDevices && navigator.mediaDevices.enumerateDevices) {
      const devs = await navigator.mediaDevices.enumerateDevices();
      const outs = devs.filter((d) => d.kind === "audiooutput");
      let html = '<option value="">Выключено (только основной вывод)</option>';
      outs.forEach((d, idx) => {
        const label = d.label || `Аудиовыход ${idx + 1}`;
        const selected = d.deviceId === SEC_DEVICE_ID ? "selected" : "";
        html += `<option value="${escHtml(d.deviceId)}" ${selected}>${escHtml(label)}</option>`;
      });
      sel.innerHTML = html;
    }
  } catch (e) {}
}

function onSecDeviceChanged(devId) {
  SEC_DEVICE_ID = devId || "";
  localStorage.setItem("sunclo2_sec_dev", SEC_DEVICE_ID);
  if (SEC_DEVICE_ID) {
    ensureSecMusicAudio();
    if (activeAudio.src && !activeAudio.paused) {
      syncSecondaryMusic(activeAudio.src, activeAudio.currentTime, true);
    }
    toast("2-й аудиовывод (VB-Cable) подключён");
  } else {
    if (secMusicAudio) secMusicAudio.pause();
    toast("2-й аудиовывод отключён");
  }
}

function openSoundboard() {
  nav("soundboard");
  renderSoundboard();
}

function addLocalSounds(fileList) {
  if (!fileList || !fileList.length) return;
  let added = 0;
  for (const f of Array.from(fileList)) {
    if (!f.type.startsWith("audio/") && !/\.(mp3|wav|ogg|flac|m4a|opus)$/i.test(f.name)) continue;
    const id = "pad_" + Date.now() + "_" + Math.random().toString(36).slice(2, 7);
    const name = f.name.replace(/\.[^.]+$/, "");
    const ext = (f.name.split(".").pop() || "mp3").toLowerCase();
    const mime = f.type || "audio/mpeg";
    const padObj = { id, name, ext, mime, url: URL.createObjectURL(f), hotkey: "" };
    LOCAL_PADS.push(padObj);
    added++;
    const rd = new FileReader();
    rd.onload = () => {
      const res = String(rd.result || "");
      const idx = res.indexOf(",");
      if (idx > 0) {
        const dataB64 = res.slice(idx + 1);
        tauriInvoke("soundpad_save", { id, name, ext, mime, dataB64 });
      }
    };
    rd.readAsDataURL(f);
  }
  if (added) {
    renderSoundboard();
    renderSidebar();
    toast(`Добавлено и сохранено звуков: ${added}`);
  }
}

async function loadSavedSoundpad() {
  try {
    const saved = await tauriInvoke("soundpad_list");
    if (Array.isArray(saved) && saved.length) {
      LOCAL_PADS = saved.map((p) => ({
        id: p.id,
        name: p.name,
        ext: p.ext || "mp3",
        mime: p.mime || "audio/mpeg",
        hotkey: p.hotkey || "",
        url: "",
      }));
      renderSidebar();
      syncAllGlobalHotkeys();
    }
  } catch (e) {}
}

function renderSoundboard() {
  const grid = document.getElementById("padGrid");
  if (!grid) return;
  if (!LOCAL_PADS.length) {
    grid.innerHTML = `<div class="empty-box" style="grid-column:1/-1;padding:42px 16px">
      Нет локальных звуков.<br>Нажмите <b>«+ Добавить звуки»</b> или перетащите MP3 / WAV / OGG файлы прямо в это окно.
    </div>`;
    return;
  }
  grid.innerHTML = LOCAL_PADS.map((p) => `
    <div class="pad-card" id="padcard-${p.id}" onclick="playLocalPad('${p.id}')">
      <div class="pad-top">
        <button class="pad-hk" onclick="event.stopPropagation();bindPadHotkey('${p.id}')" title="Назначить глобальную клавишу">
          ${BINDING_PAD_ID === p.id ? "Нажмите клавишу..." : (p.hotkey || "+ Хоткей")}
        </button>
        <button class="pad-del" onclick="event.stopPropagation();deleteLocalPad('${p.id}')" title="Удалить">✕</button>
      </div>
      <div class="pad-name">${escHtml(p.name)}</div>
    </div>`).join("");
}

async function playLocalPad(id) {
  const p = LOCAL_PADS.find((x) => x.id === id);
  if (!p) return;
  if (!p.url) {
    const dataUrl = await tauriInvoke("soundpad_read", { id: p.id });
    if (!dataUrl) { toast("Файл звука не найден"); return; }
    p.url = dataUrl;
  }
  const vol = Number(document.getElementById("volSlider").value) / 100;
  const a1 = new Audio(p.url);
  a1.volume = vol;
  ACTIVE_PAD_AUDIOS.push(a1);
  const card = document.getElementById("padcard-" + id);
  if (card) card.classList.add("playing");
  a1.onended = () => {
    if (card) card.classList.remove("playing");
    ACTIVE_PAD_AUDIOS = ACTIVE_PAD_AUDIOS.filter((x) => x !== a1);
  };
  a1.play().catch(() => {});

  if (SEC_DEVICE_ID) {
    const a2 = new Audio(p.url);
    a2.volume = vol;
    if (typeof a2.setSinkId === "function") {
      a2.setSinkId(SEC_DEVICE_ID).then(() => a2.play().catch(() => {})).catch(() => {});
    }
    ACTIVE_PAD_AUDIOS.push(a2);
    a2.onended = () => { ACTIVE_PAD_AUDIOS = ACTIVE_PAD_AUDIOS.filter((x) => x !== a2); };
  }
}

function bindPadHotkey(id) {
  BINDING_ACTION_ID = null;
  BINDING_PAD_ID = id;
  renderSoundboard();
  toast("Нажмите любую клавишу для привязки (Esc — отмена, Backspace — очистить)");
}

function deleteLocalPad(id) {
  const p = LOCAL_PADS.find((x) => x.id === id);
  if (p && p.url && p.url.startsWith("blob:")) { try { URL.revokeObjectURL(p.url); } catch (e) {} }
  LOCAL_PADS = LOCAL_PADS.filter((x) => x.id !== id);
  tauriInvoke("soundpad_delete", { id });
  syncAllGlobalHotkeys();
  renderSoundboard();
  renderSidebar();
}

function stopAllSounds() {
  ACTIVE_PAD_AUDIOS.forEach((a) => { try { a.pause(); a.currentTime = 0; } catch (e) {} });
  ACTIVE_PAD_AUDIOS = [];
  document.querySelectorAll(".pad-card.playing").forEach((el) => el.classList.remove("playing"));
  if (!activeAudio.paused) {
    activeAudio.pause();
    setPlayStateUI(false);
  }
  if (secMusicAudio) secMusicAudio.pause();
  tauriInvoke("rpc_clear");
  toast("Все звуки остановлены");
}

// Drag & Drop аудиофайлов на саундборд
window.addEventListener("dragover", (e) => { e.preventDefault(); });
window.addEventListener("drop", (e) => {
  e.preventDefault();
  if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length) {
    addLocalSounds(e.dataTransfer.files);
    if (document.getElementById("view-soundboard").classList.contains("hide")) openSoundboard();
  }
});

// 4. История прослушиваний
function loadHistory() {
  try { return JSON.parse(localStorage.getItem("sunclo2_history") || "[]"); }
  catch (e) { return []; }
}
function recordHistory(t) {
  if (!t || !t.title) return;
  let h = loadHistory();
  const key = `${(t.artist || "").toLowerCase()}::${(t.title || "").toLowerCase()}`;
  h = h.filter((x) => `${(x.artist || "").toLowerCase()}::${(x.title || "").toLowerCase()}` !== key);
  h.unshift({ title: t.title, artist: t.artist || "", thumbnail: t.thumbnail || "", ts: Date.now() });
  if (h.length > 100) h = h.slice(0, 100);
  localStorage.setItem("sunclo2_history", JSON.stringify(h));
}
function openHistory() {
  nav("history");
  const list = document.getElementById("histList");
  const h = loadHistory();
  if (!h.length) {
    list.innerHTML = '<div class="empty-box">История пока пуста.<br>Включите любой трек, и он появится здесь.</div>';
    return;
  }
  list.innerHTML = h.map((t, i) => `
    <div class="track-row" onclick="playSingle('${(t.title || "").replace(/'/g, "")}','${(t.artist || "").replace(/'/g, "")}','${(t.thumbnail || "").replace(/'/g, "")}')">
      <div class="tr-num">${i + 1}</div>
      <img class="tr-cov" src="${t.thumbnail ? absUrl(t.thumbnail) : DEFAULT_COV}" loading="lazy" alt="" />
      <div class="tr-info">
        <div class="tr-title">${escHtml(t.title)}</div>
        <div class="tr-art">${escHtml(t.artist || "")}</div>
      </div>
    </div>`).join("");
}

// 5. Настройки и нативный Rust Discord Rich Presence
let RPC_ENABLED = localStorage.getItem("sunclo2_rpc") !== "0";
let LAST_RPC_TS = 0;

async function openSettings() {
  nav("settings");
  renderThemes();
  syncScaleSliders();
  renderHotkeys();
  renderEqBands();
  refreshAudioDevices();
  const tog = document.getElementById("rpcToggle");
  if (tog) tog.checked = RPC_ENABLED;
  const tTog = document.getElementById("trayToggle");
  if (tTog) tTog.checked = MINIMIZE_TO_TRAY;
  const st = await tauriInvoke("rpc_status");
  const badge = document.getElementById("rpcStatusBadge");
  if (badge && st) badge.textContent = st;
}

async function toggleDiscordRpc(enabled) {
  RPC_ENABLED = !!enabled;
  localStorage.setItem("sunclo2_rpc", RPC_ENABLED ? "1" : "0");
  const st = await tauriInvoke("rpc_set_enabled", { enabled: RPC_ENABLED });
  const badge = document.getElementById("rpcStatusBadge");
  if (badge && st) badge.textContent = st;
  if (RPC_ENABLED && CUR_TRACK) syncDiscordRpc(true);
}

function syncDiscordRpc(force) {
  if (!RPC_ENABLED || !CUR_TRACK) return;
  const now = performance.now();
  if (!force && now - LAST_RPC_TS < 5000) return;
  LAST_RPC_TS = now;
  tauriInvoke("rpc_update", {
    title: CUR_TRACK.title || "Sunclo",
    artist: CUR_TRACK.artist || "Sunclo",
    posSec: activeAudio.currentTime || 0,
    durSec: activeAudio.duration || 0,
    playing: !activeAudio.paused,
    coverUrl: CUR_TRACK.thumbnail || "",
  }).then((st) => {
    const badge = document.getElementById("rpcStatusBadge");
    if (badge && st) badge.textContent = st;
  });
}

// Инициализируем Discord RPC на старте (включён по умолчанию)
tauriInvoke("rpc_set_enabled", { enabled: RPC_ENABLED });

// 6. Мини-плеер и Игровой HUD (1-в-1 как в первой версии + перемещение с линиями + настройка размера)
let COMPACT_MODE = "full";
let MINI_PINNED = true;
let HUD_SHOW_LYRICS = localStorage.getItem("sunclo2_hud_lyr") === "1";
let MINI_SCALE = Math.max(80, Math.min(150, Number(localStorage.getItem("sunclo2_mini_scale") || 100)));
let HUD_SCALE = Math.max(80, Math.min(150, Number(localStorage.getItem("sunclo2_hud_scale") || 100)));
let HUD_RAF = 0;
let HUD_PHASE = 0;
let HUD_LAST_TS = 0;

function syncScaleSliders() {
  const ms = document.getElementById("miniScaleSlider");
  const ml = document.getElementById("miniScaleLbl");
  const mp = document.getElementById("miniPreviewBox");
  if (ms) { ms.value = MINI_SCALE; ms.style.setProperty("--val", ((MINI_SCALE - 80) / 70 * 100) + "%"); }
  if (ml) ml.textContent = MINI_SCALE + "%";
  if (mp) mp.style.transform = `scale(${(MINI_SCALE / 100) * 0.88})`;

  const hs = document.getElementById("hudScaleSlider");
  const hl = document.getElementById("hudScaleLbl");
  const hp = document.getElementById("hudPreviewBox");
  const hpl = document.getElementById("hudPreviewLyric");
  const hlt = document.getElementById("hudLyrSettingToggle");
  if (hs) { hs.value = HUD_SCALE; hs.style.setProperty("--val", ((HUD_SCALE - 80) / 70 * 100) + "%"); }
  if (hl) hl.textContent = HUD_SCALE + "%";
  if (hp) hp.style.transform = `scale(${(HUD_SCALE / 100) * 0.88})`;
  if (hpl) hpl.classList.toggle("hide", !HUD_SHOW_LYRICS);
  if (hlt) hlt.checked = HUD_SHOW_LYRICS;
}
syncScaleSliders();

function applyCompactScale(mode) {
  if (mode === "mini") {
    const k = MINI_SCALE / 100;
    const el = document.getElementById("miniShell");
    if (el) {
      el.style.zoom = k;
      el.style.width = (100 / k) + "vw";
      el.style.height = (100 / k) + "vh";
    }
    tauriInvoke("set_compact_size", { width: Math.round(372 * k), height: Math.round(162 * k) });
  } else if (mode === "hud") {
    const k = HUD_SCALE / 100;
    const el = document.getElementById("hudShell");
    if (el) {
      el.style.zoom = k;
      el.style.width = (100 / k) + "vw";
      el.style.height = (100 / k) + "vh";
      el.classList.toggle("with-lyrics", HUD_SHOW_LYRICS);
    }
    const baseH = HUD_SHOW_LYRICS ? 100 : 62;
    tauriInvoke("set_compact_size", { width: Math.round(320 * k), height: Math.round(baseH * k) });
  }
}

function setCompactScale(mode, pct) {
  const v = Math.max(80, Math.min(150, Math.round(pct)));
  if (mode === "mini") {
    MINI_SCALE = v;
    localStorage.setItem("sunclo2_mini_scale", String(v));
  } else {
    HUD_SCALE = v;
    localStorage.setItem("sunclo2_hud_scale", String(v));
  }
  syncScaleSliders();
  if (COMPACT_MODE === mode) applyCompactScale(mode);
}

function stepCompactScale(mode, delta) {
  setCompactScale(mode, (mode === "mini" ? MINI_SCALE : HUD_SCALE) + delta);
}

function setHudLyrics(enabled) {
  HUD_SHOW_LYRICS = !!enabled;
  localStorage.setItem("sunclo2_hud_lyr", HUD_SHOW_LYRICS ? "1" : "0");
  syncScaleSliders();
  const lEl = document.getElementById("hudLyric");
  if (lEl) {
    lEl.classList.toggle("hide", !HUD_SHOW_LYRICS);
    if (HUD_SHOW_LYRICS) {
      lEl.textContent = ACTIVE_LRC_IDX >= 0 && LRC_LINES[ACTIVE_LRC_IDX] ? LRC_LINES[ACTIVE_LRC_IDX].text : "";
    }
  }
  if (COMPACT_MODE === "hud") applyCompactScale("hud");
}

// Нативное перетаскивание Мини-плеера и Игрового HUD + линии выравнивания (1:4, 1:3, 1:2)
function bindCompactDrag(el) {
  if (!el) return;
  el.addEventListener("mousedown", (e) => {
    if (e.button !== 0 || e.detail >= 2) return;
    if (e.target.closest("button, input, #hudMenu")) return;
    tauriInvoke("start_compact_drag");
  });
  el.addEventListener("wheel", (e) => {
    if (!e.ctrlKey || COMPACT_MODE === "full") return;
    e.preventDefault();
    stepCompactScale(COMPACT_MODE, e.deltaY < 0 ? 5 : -5);
  }, { passive: false });
}
bindCompactDrag(document.getElementById("miniShell"));
bindCompactDrag(document.getElementById("hudShell"));

const miniSeekEl = document.getElementById("miniSeek");
if (miniSeekEl) {
  miniSeekEl.addEventListener("input", () => {
    SEEK_DRAGGING = true;
    miniSeekEl.style.setProperty("--val", (Number(miniSeekEl.value) / 10) + "%");
    if (activeAudio.duration > 0) {
      const mc = document.getElementById("miniCur");
      if (mc) mc.textContent = fmtTime((Number(miniSeekEl.value) / 1000) * activeAudio.duration);
    }
  });
  miniSeekEl.addEventListener("change", () => {
    SEEK_DRAGGING = false;
    if (activeAudio.duration > 0) {
      const pos = (Number(miniSeekEl.value) / 1000) * activeAudio.duration;
      activeAudio.currentTime = pos;
      if (secMusicAudio && SEC_DEVICE_ID) secMusicAudio.currentTime = pos;
      syncDiscordRpc(true);
    }
  });
}

function syncCompactTrackUI(t, cov) {
  const src = cov || DEFAULT_COV;
  const title = (t && t.title) || "Ничего не играет";
  const mCov = document.getElementById("miniCov");
  const mTitle = document.getElementById("miniTitle");
  if (mCov) mCov.src = src;
  if (mTitle) mTitle.textContent = title;
  const hCov = document.getElementById("hudCov");
  const hTitle = document.getElementById("hudTitle");
  if (hCov) hCov.src = src;
  if (hTitle) hTitle.textContent = title;
}

function toggleMiniPin() {
  MINI_PINNED = !MINI_PINNED;
  const btn = document.getElementById("miniPinBtn");
  if (btn) btn.classList.toggle("active", MINI_PINNED);
  tauriInvoke("set_always_on_top", { enabled: MINI_PINNED });
}

function drawHudWave(ts) {
  if (COMPACT_MODE !== "hud") { HUD_RAF = 0; HUD_LAST_TS = 0; return; }
  const dt = HUD_LAST_TS ? Math.min(0.05, (ts - HUD_LAST_TS) / 1000) : 0.016;
  HUD_LAST_TS = ts;

  const cvs = document.getElementById("hudWave");
  if (cvs) {
    const dpr = Math.max(1, Math.min(2, window.devicePixelRatio || 1));
    const cssW = cvs.clientWidth || 244;
    const cssH = cvs.clientHeight || 18;
    if (cvs.width !== Math.round(cssW * dpr) || cvs.height !== Math.round(cssH * dpr)) {
      cvs.width = Math.round(cssW * dpr);
      cvs.height = Math.round(cssH * dpr);
    }
    const ctx = cvs.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, cssW, cssH);

    const numBars = 40;
    const step = cssW / numBars;
    const barW = 2.6;
    const dur = activeAudio.duration || 0;
    const pos = activeAudio.currentTime || 0;
    const playing = !activeAudio.paused && !!activeAudio.src;
    const frac = dur > 0 ? Math.max(0, Math.min(1, pos / dur)) : 0;
    const filled = Math.max(playing ? 1 : 0, Math.round(frac * numBars));
    const acc = getComputedStyle(document.documentElement).getPropertyValue("--acc").trim() || "#38BDF8";
    // Плавная, спокойная скорость волны (не зависит от герцовки монитора)
    if (playing) HUD_PHASE += dt * 1.9;

    for (let i = 0; i < numBars; i++) {
      const bx = i * step + (step - barW) / 2;
      const isPlayed = i < filled;
      let bh = 3.0;
      if (isPlayed && playing) {
        const w1 = Math.sin(HUD_PHASE - i * 0.28);
        const w2 = Math.sin(HUD_PHASE * 0.65 + i * 0.42) * 0.35;
        const norm = Math.max(0, Math.min(1, 0.5 + 0.36 * (w1 + w2)));
        bh = 4.0 + norm * 11.5;
        ctx.fillStyle = i === filled - 1 ? "#FFFFFF" : acc;
      } else if (isPlayed) {
        bh = 5.5;
        ctx.fillStyle = acc;
      } else {
        bh = 3.0;
        ctx.fillStyle = "rgba(148, 163, 184, 0.28)";
      }
      const by = (cssH - bh) / 2;
      ctx.beginPath();
      ctx.roundRect(bx, by, barW, bh, barW / 2);
      ctx.fill();
    }
  }
  HUD_RAF = requestAnimationFrame(drawHudWave);
}

function openHudMenu(e) {
  e.preventDefault();
  const menu = document.getElementById("hudMenu");
  const txt = document.getElementById("hudMenuLyrTxt");
  if (txt) txt.textContent = (HUD_SHOW_LYRICS ? "✓ " : "   ") + "Показывать караоке";
  if (menu) menu.classList.toggle("hide");
}
window.addEventListener("click", (e) => {
  const menu = document.getElementById("hudMenu");
  if (menu && !menu.classList.contains("hide") && !menu.contains(e.target)) {
    menu.classList.add("hide");
  }
});

function toggleHudLyrics() {
  const menu = document.getElementById("hudMenu");
  if (menu) menu.classList.add("hide");
  setHudLyrics(!HUD_SHOW_LYRICS);
}

function enterCompactMode(mode) {
  COMPACT_MODE = mode;
  document.querySelector(".app").classList.add("hide");
  document.documentElement.classList.toggle("mini-mode", mode === "mini");
  document.documentElement.classList.toggle("hud-mode", mode === "hud");
  document.getElementById("miniShell").classList.toggle("hide", mode !== "mini");
  document.getElementById("hudShell").classList.toggle("hide", mode !== "hud");

  syncCompactTrackUI(CUR_TRACK, CUR_TRACK ? CUR_TRACK.thumbnail : DEFAULT_COV);
  setPlayStateUI(!activeAudio.paused && !!activeAudio.src);
  updateFavBtn();

  if (mode === "mini") {
    MINI_PINNED = true;
    const pinBtn = document.getElementById("miniPinBtn");
    if (pinBtn) pinBtn.classList.add("active");
    tauriInvoke("set_window_mode", { mode: "mini" }).then(() => {
      if (COMPACT_MODE === "mini") applyCompactScale("mini");
    });
  } else if (mode === "hud") {
    const lEl = document.getElementById("hudLyric");
    if (lEl) {
      lEl.classList.toggle("hide", !HUD_SHOW_LYRICS);
      lEl.textContent = ACTIVE_LRC_IDX >= 0 && LRC_LINES[ACTIVE_LRC_IDX] ? LRC_LINES[ACTIVE_LRC_IDX].text : "";
    }
    tauriInvoke("set_window_mode", { mode: HUD_SHOW_LYRICS ? "hud_lyrics" : "hud" }).then(() => {
      if (COMPACT_MODE === "hud") applyCompactScale("hud");
    });
    HUD_LAST_TS = 0;
    if (!HUD_RAF) HUD_RAF = requestAnimationFrame(drawHudWave);
  }
}

function exitCompactMode() {
  COMPACT_MODE = "full";
  if (HUD_RAF) { cancelAnimationFrame(HUD_RAF); HUD_RAF = 0; HUD_LAST_TS = 0; }
  document.documentElement.classList.remove("mini-mode", "hud-mode");
  const ms = document.getElementById("miniShell");
  const hs = document.getElementById("hudShell");
  if (ms) { ms.classList.add("hide"); ms.style.zoom = ""; }
  if (hs) { hs.classList.add("hide"); hs.style.zoom = ""; }
  const menu = document.getElementById("hudMenu");
  if (menu) menu.classList.add("hide");
  document.querySelector(".app").classList.remove("hide");
  tauriInvoke("set_window_mode", { mode: "full" });
}

// ============================================================
// STAGE 3: Global Hotkeys, System Tray, Queue & Playlist Mgmt,
// Auto-Retry & Updates, 5-Band Web Audio Equalizer
// ============================================================

// 7. Трей (Minimize to Tray)
let MINIMIZE_TO_TRAY = localStorage.getItem("sunclo2_tray") !== "0";
tauriInvoke("set_minimize_to_tray", { enabled: MINIMIZE_TO_TRAY });
function toggleMinimizeToTray(enabled) {
  MINIMIZE_TO_TRAY = !!enabled;
  localStorage.setItem("sunclo2_tray", MINIMIZE_TO_TRAY ? "1" : "0");
  tauriInvoke("set_minimize_to_tray", { enabled: MINIMIZE_TO_TRAY });
}

// 8. Глобальные хоткеи поверх игр (Win32 RegisterHotKey)
const DEFAULT_PLAYER_HOTKEYS = {
  play_pause: "Alt+F9",
  next: "Alt+F10",
  prev: "Alt+F8",
  vol_up: "Alt+ArrowUp",
  vol_down: "Alt+ArrowDown",
  toggle_hud: "Alt+KeyH",
  stop_all: "Alt+KeyS",
};
const HOTKEY_LABELS = {
  play_pause: "Пауза / Продолжить",
  next: "Следующий трек",
  prev: "Предыдущий трек",
  vol_up: "Громче (+10%)",
  vol_down: "Тише (-10%)",
  toggle_hud: "Вкл/выкл Игровой HUD",
  stop_all: "Стоп все звуки",
};
let PLAYER_HOTKEYS = (() => {
  try {
    const saved = JSON.parse(localStorage.getItem("sunclo2_hotkeys") || "null");
    return saved && typeof saved === "object" ? { ...DEFAULT_PLAYER_HOTKEYS, ...saved } : { ...DEFAULT_PLAYER_HOTKEYS };
  } catch (e) {
    return { ...DEFAULT_PLAYER_HOTKEYS };
  }
})();
let BINDING_ACTION_ID = null;

function syncAllGlobalHotkeys() {
  const binds = {};
  for (const [k, v] of Object.entries(PLAYER_HOTKEYS)) {
    if (v) binds["player:" + k] = v;
  }
  for (const p of LOCAL_PADS) {
    if (p.hotkey) binds["pad:" + p.id] = p.hotkey;
  }
  tauriInvoke("hotkeys_set", { binds });
}

function renderHotkeys() {
  const box = document.getElementById("hotkeysGrid");
  if (!box) return;
  box.innerHTML = Object.entries(HOTKEY_LABELS).map(([id, label]) => `
    <div class="hk-row">
      <span>${label}</span>
      <button class="hk-btn" onclick="startBindAction('${id}')">
        ${BINDING_ACTION_ID === id ? "Нажмите клавиши..." : (PLAYER_HOTKEYS[id] || "Не задано")}
      </button>
    </div>`).join("");
}

function startBindAction(id) {
  BINDING_PAD_ID = null;
  BINDING_ACTION_ID = id;
  renderHotkeys();
  toast("Нажмите комбинацию клавиш (Esc — отмена, Backspace — очистить)");
}

function resetPlayerHotkeys() {
  PLAYER_HOTKEYS = { ...DEFAULT_PLAYER_HOTKEYS };
  localStorage.setItem("sunclo2_hotkeys", JSON.stringify(PLAYER_HOTKEYS));
  renderHotkeys();
  syncAllGlobalHotkeys();
  toast("Хоткеи сброшены по умолчанию");
}

function handleActionId(action) {
  if (!action) return;
  if (action === "player:play_pause" || action === "play_pause") togglePlay();
  else if (action === "player:next") playStep(1);
  else if (action === "player:prev") playStep(-1);
  else if (action === "player:stop_all" || action === "stop_all") stopAllSounds();
  else if (action === "player:toggle_hud") {
    if (COMPACT_MODE === "hud") exitCompactMode();
    else enterCompactMode("hud");
  } else if (action === "mini") {
    enterCompactMode("mini");
  } else if (action === "hud") {
    enterCompactMode("hud");
  } else if (action === "player:vol_up" || action === "player:vol_down") {
    const delta = action === "player:vol_up" ? 10 : -10;
    const next = Math.max(0, Math.min(100, Number(volEl.value) + delta));
    volEl.value = next;
    volEl.dispatchEvent(new Event("input"));
  } else if (action.startsWith("pad:")) {
    playLocalPad(action.slice(4));
  }
}

if (window.__TAURI__ && window.__TAURI__.event && window.__TAURI__.event.listen) {
  window.__TAURI__.event.listen("global-hotkey", (ev) => handleActionId(ev.payload));
  window.__TAURI__.event.listen("tray-action", (ev) => handleActionId(ev.payload));
}

// 9. Очередь воспроизведения и управление плейлистами
function setDrawerTab(tab) {
  DRAWER_TAB = tab;
  document.getElementById("drTabLrc").classList.toggle("active", tab === "lyrics");
  document.getElementById("drTabQueue").classList.toggle("active", tab === "queue");
  document.getElementById("drLyricsPanel").classList.toggle("hide", tab !== "lyrics");
  document.getElementById("drQueuePanel").classList.toggle("hide", tab !== "queue");
  if (tab === "queue") renderQueueDrawer();
}

function renderQueueDrawer() {
  const list = document.getElementById("drQueueList");
  if (!list) return;
  if (!QUEUE.length) {
    list.innerHTML = '<div class="empty-box">Очередь пуста.<br>Включите любой чарт или плейлист.</div>';
    return;
  }
  list.innerHTML = QUEUE.slice(0, 120).map((t, i) => `
    <div class="track-row ${i === CUR_IDX ? "playing" : ""}" onclick="playIdx(${i})">
      <div class="tr-num">${i + 1}</div>
      <img class="tr-cov" src="${t.thumbnail || DEFAULT_COV}" loading="lazy" alt="" />
      <div class="tr-info">
        <div class="tr-title">${escHtml(t.title)}</div>
        <div class="tr-art">${escHtml(t.artist || "")}</div>
      </div>
      <button class="ghost-ico sm" onclick="event.stopPropagation();removeFromQueue(${i})" title="Убрать из очереди">✕</button>
    </div>`).join("");
}

function removeFromQueue(idx) {
  if (idx < 0 || idx >= QUEUE.length) return;
  QUEUE.splice(idx, 1);
  if (idx < CUR_IDX) CUR_IDX -= 1;
  else if (idx === CUR_IDX) CUR_IDX = Math.min(CUR_IDX, QUEUE.length - 1);
  renderQueueDrawer();
}

async function removeTrackFromCurrentPl(idx) {
  if (!ACTIVE_USER_PLAYLIST || !TOKEN) return;
  const tr = QUEUE[idx];
  if (!tr) return;
  await fetchSyncState();
  const tn = (tr.title || "").toLowerCase(), an = (tr.artist || "").toLowerCase();
  for (const p of (SYNC_PAYLOAD.pads || [])) {
    if ((p.name || "").toLowerCase() === tn && (p.artist || "").toLowerCase() === an) {
      p.playlists = (p.playlists || []).filter((n) => n !== ACTIVE_USER_PLAYLIST);
    }
  }
  await pushSyncState();
  renderSidebar();
  openUserPlaylist(ACTIVE_USER_PLAYLIST);
  toast("Трек удалён из плейлиста");
}

function renameCurrentPlaylist() {
  if (!ACTIVE_USER_PLAYLIST || !TOKEN) return;
  document.getElementById("renamePlInp").value = ACTIVE_USER_PLAYLIST;
  document.getElementById("renamePlModal").classList.remove("hide");
  setTimeout(() => document.getElementById("renamePlInp").focus(), 40);
}
async function submitRenamePlaylist() {
  if (!ACTIVE_USER_PLAYLIST || !TOKEN) return;
  const oldName = ACTIVE_USER_PLAYLIST;
  const newName = (document.getElementById("renamePlInp").value || "").trim();
  closeModal("renamePlModal");
  if (!newName || newName === oldName) return;
  await fetchSyncState();
  SYNC_PAYLOAD.playlists = (SYNC_PAYLOAD.playlists || []).map((n) => (n === oldName ? newName : n));
  for (const p of (SYNC_PAYLOAD.pads || [])) {
    if (Array.isArray(p.playlists)) {
      p.playlists = p.playlists.map((n) => (n === oldName ? newName : n));
    }
  }
  await pushSyncState();
  renderSidebar();
  openUserPlaylist(newName);
  toast(`Переименовано в «${newName}»`);
}

let DEL_PL_CONFIRM = "";
async function deleteCurrentPlaylist() {
  if (!ACTIVE_USER_PLAYLIST || !TOKEN) return;
  const name = ACTIVE_USER_PLAYLIST;
  if (DEL_PL_CONFIRM !== name) {
    DEL_PL_CONFIRM = name;
    toast(`Нажмите «Удалить» ещё раз, чтобы удалить «${name}»`);
    setTimeout(() => { if (DEL_PL_CONFIRM === name) DEL_PL_CONFIRM = ""; }, 4000);
    return;
  }
  DEL_PL_CONFIRM = "";
  await fetchSyncState();
  SYNC_PAYLOAD.playlists = (SYNC_PAYLOAD.playlists || []).filter((n) => n !== name);
  for (const p of (SYNC_PAYLOAD.pads || [])) {
    if (Array.isArray(p.playlists)) {
      p.playlists = p.playlists.filter((n) => n !== name);
    }
  }
  await pushSyncState();
  ACTIVE_USER_PLAYLIST = "";
  renderSidebar();
  nav("home");
  toast(`Плейлист «${name}» удалён`);
}

async function createSharedPlaylist() {
  if (!TOKEN) { onUserClick(); return; }
  const name = (document.getElementById("shPlName").value || "").trim();
  const friend = (document.getElementById("shPlFriend").value || "").trim();
  if (!name) { toast("Введите название общего плейлиста"); return; }
  const r = await fetch(API + "/api/shared-playlists", {
    method: "POST", headers: hdrs(),
    body: JSON.stringify({ name, member_usernames: friend ? [friend] : [] }),
  });
  const d = await r.json().catch(() => ({}));
  if (!r.ok) { toast(d.detail || "Не удалось создать общий плейлист"); return; }
  document.getElementById("shPlName").value = "";
  document.getElementById("shPlFriend").value = "";
  await fetchSyncState();
  openFriends();
  toast(`Создан общий плейлист «${name}»`);
}

// 10. Автоповтор сети и реальное 1-клик автообновление Sunclo 2.0
const LOCAL_APP_VERSION = "2.2.2";
let UPDATE_INFO = null;
function retryHomeLoad() {
  initHome();
}
function isNewerVersion(remote, local) {
  const pa = String(remote || "").replace(/[^0-9.]/g, "").split(".").map(Number);
  const pb = String(local || "").replace(/[^0-9.]/g, "").split(".").map(Number);
  for (let i = 0; i < Math.max(pa.length, pb.length); i++) {
    const a = pa[i] || 0, b = pb[i] || 0;
    if (a > b) return true;
    if (a < b) return false;
  }
  return false;
}
async function checkAppUpdate(manual = false) {
  try {
    const ver = (await tauriInvoke("get_app_version")) || LOCAL_APP_VERSION;
    const lbl = document.getElementById("appVerLbl");
    if (lbl) lbl.textContent = `Версия Sunclo ${ver} (Rust)`;
    const d = await fetch(API + "/api/version").then((r) => r.json());
    const srv = String(d.version || "").trim();
    if (srv && isNewerVersion(srv, ver) && d.has_binary) {
      UPDATE_INFO = d;
      const pill = document.getElementById("updPill");
      if (pill) {
        pill.textContent = `Обновить до v${srv}`;
        pill.classList.remove("hide");
      }
      openUpdateLink();
    } else if (manual) {
      toast(`У вас последняя версия Sunclo ${ver}`);
    }
  } catch (e) {
    if (manual) toast("Не удалось проверить обновления");
  }
}
function openUpdateLink() {
  if (!UPDATE_INFO) { openExternal(API + "/download"); return; }
  document.getElementById("updTitle").textContent = `Доступна версия Sunclo ${UPDATE_INFO.version}`;
  document.getElementById("updBody").textContent = UPDATE_INFO.changelog || "Новые функции, улучшения и исправления.";
  document.getElementById("updProgWrap").classList.add("hide");
  const btn = document.getElementById("updInstallBtn");
  btn.disabled = false;
  btn.textContent = "Обновить сейчас";
  document.getElementById("updateModal").classList.remove("hide");
}
async function installAppUpdate() {
  if (!UPDATE_INFO) return;
  if (!CACHE_PORT) { openExternal(API + "/download"); return; }
  const btn = document.getElementById("updInstallBtn");
  const wrap = document.getElementById("updProgWrap");
  const bar = document.getElementById("updProgBar");
  const txt = document.getElementById("updProgTxt");
  btn.disabled = true;
  btn.textContent = "Загрузка...";
  wrap.classList.remove("hide");
  bar.style.width = "10%";
  txt.textContent = "Скачиваем новую версию...";
  try {
    const dlUrl = absUrl(UPDATE_INFO.download_url || "/api/download/latest");
    const resp = await fetch(dlUrl);
    if (!resp.ok) throw new Error("HTTP " + resp.status);
    const total = Number(resp.headers.get("content-length") || UPDATE_INFO.size || 0);
    const reader = resp.body ? resp.body.getReader() : null;
    let blob;
    if (reader) {
      const chunks = [];
      let received = 0;
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        chunks.push(value);
        received += value.length;
        if (total > 0) {
          const pct = Math.min(95, Math.round((received / total) * 95));
          bar.style.width = pct + "%";
          txt.textContent = `Скачано ${(received / 1048576).toFixed(1)} / ${(total / 1048576).toFixed(1)} МБ (${pct}%)`;
        }
      }
      blob = new Blob(chunks, { type: "application/octet-stream" });
    } else {
      blob = await resp.blob();
    }
    bar.style.width = "98%";
    txt.textContent = "Устанавливаем и перезапускаем Sunclo...";
    const put = await fetch(`http://127.0.0.1:${CACHE_PORT}/save_update`, { method: "POST", body: blob });
    if (!put.ok) throw new Error("Не удалось сохранить обновление");
    bar.style.width = "100%";
    await tauriInvoke("apply_self_update");
  } catch (e) {
    txt.textContent = "Ошибка загрузки — открываю страницу скачивания...";
    btn.disabled = false;
    btn.textContent = "Повторить";
    openExternal(API + "/download");
  }
}

// 11. 5-полосный эквалайзер (Web Audio API)
const EQ_FREQS = [60, 230, 910, 3600, 14000];
const EQ_LABELS = ["60 Гц", "230 Гц", "910 Гц", "3.6 кГц", "14 кГц"];
const EQ_PRESETS = {
  flat: [0, 0, 0, 0, 0],
  bass: [7, 4, 0, -1, 1],
  phonk: [8, 5, -2, 3, 5],
  pop: [-1, 3, 4, 2, -1],
  vocal: [-2, 1, 5, 4, 1],
  rock: [5, 2, -1, 3, 5],
};
let EQ_GAINS = (() => {
  try {
    const a = JSON.parse(localStorage.getItem("sunclo2_eq") || "null");
    return Array.isArray(a) && a.length === 5 ? a.map(Number) : [0, 0, 0, 0, 0];
  } catch (e) { return [0, 0, 0, 0, 0]; }
})();
let eqCtx = null;
let eqFilters = [];
let eqAnalyser = null;
let eqConvolver = null;
let eqDryGain = null;
let eqWetGain = null;

function _makeReverbImpulse(ctx, seconds = 2.4, decay = 2.6) {
  const rate = ctx.sampleRate;
  const len = Math.floor(rate * seconds);
  const buf = ctx.createBuffer(2, len, rate);
  for (let ch = 0; ch < 2; ch++) {
    const data = buf.getChannelData(ch);
    for (let i = 0; i < len; i++) {
      data[i] = (Math.random() * 2 - 1) * Math.pow(1 - i / len, decay);
    }
  }
  return buf;
}

function ensureEqConnected() {
  if (eqCtx) {
    if (eqCtx.state === "suspended") eqCtx.resume().catch(() => {});
    return;
  }
  try {
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return;
    eqCtx = new AC();
    eqFilters = EQ_FREQS.map((freq, idx) => {
      const f = eqCtx.createBiquadFilter();
      f.type = idx === 0 ? "lowshelf" : (idx === 4 ? "highshelf" : "peaking");
      f.frequency.value = freq;
      f.Q.value = 1.0;
      f.gain.value = EQ_GAINS[idx] || 0;
      return f;
    });
    for (let i = 0; i < eqFilters.length - 1; i++) eqFilters[i].connect(eqFilters[i + 1]);
    eqAnalyser = eqCtx.createAnalyser();
    eqAnalyser.fftSize = 128;
    eqAnalyser.smoothingTimeConstant = 0.82;
    eqDryGain = eqCtx.createGain();
    eqWetGain = eqCtx.createGain();
    eqDryGain.gain.value = 1.0;
    eqWetGain.gain.value = FX_REVERB || 0;
    eqConvolver = eqCtx.createConvolver();
    eqConvolver.buffer = _makeReverbImpulse(eqCtx);

    const lastEq = eqFilters[eqFilters.length - 1];
    lastEq.connect(eqDryGain);
    lastEq.connect(eqConvolver);
    eqConvolver.connect(eqWetGain);
    eqDryGain.connect(eqAnalyser);
    eqWetGain.connect(eqAnalyser);
    eqAnalyser.connect(eqCtx.destination);

    [document.getElementById("audMain"), document.getElementById("audPreload")].forEach((aud) => {
      if (aud) {
        const src = eqCtx.createMediaElementSource(aud);
        src.connect(eqFilters[0]);
      }
    });
  } catch (e) {}
}

function setEqBand(idx, db) {
  EQ_GAINS[idx] = Math.max(-12, Math.min(12, Number(db)));
  localStorage.setItem("sunclo2_eq", JSON.stringify(EQ_GAINS));
  ensureEqConnected();
  if (eqFilters[idx]) eqFilters[idx].gain.value = EQ_GAINS[idx];
  renderEqBands();
}

function applyEqPreset(name) {
  const p = EQ_PRESETS[name] || EQ_PRESETS.flat;
  EQ_GAINS = [...p];
  localStorage.setItem("sunclo2_eq", JSON.stringify(EQ_GAINS));
  ensureEqConnected();
  eqFilters.forEach((f, i) => { f.gain.value = EQ_GAINS[i]; });
  renderEqBands();
  toast(`Эквалайзер: ${name.toUpperCase()}`);
}

function renderEqBands() {
  const box = document.getElementById("eqBands");
  if (!box) return;
  box.innerHTML = EQ_LABELS.map((lbl, i) => {
    const v = EQ_GAINS[i] || 0;
    const pct = ((v + 12) / 24) * 100;
    return `
      <div class="eq-row">
        <span class="eq-freq">${lbl}</span>
        <input class="seek-slider" type="range" min="-12" max="12" step="1" value="${v}" style="--val:${pct}%" oninput="setEqBand(${i}, this.value)" />
        <span class="eq-db">${v > 0 ? "+" + v : v} dB</span>
      </div>`;
  }).join("");
}

// Хоткеи саундборда, настройка глобальных биндов и Пробел — Play/Pause
window.addEventListener("keydown", (e) => {
  if (BINDING_PAD_ID || BINDING_ACTION_ID) {
    if (["Control", "Alt", "Shift", "Meta"].includes(e.key)) return;
    e.preventDefault();
    if (e.key === "Escape") {
      BINDING_PAD_ID = null;
      BINDING_ACTION_ID = null;
      renderSoundboard();
      renderHotkeys();
      return;
    }
    const combo = e.key === "Backspace"
      ? ""
      : (e.ctrlKey ? "Ctrl+" : "") + (e.altKey ? "Alt+" : "") + (e.shiftKey ? "Shift+" : "") + e.code;

    if (BINDING_PAD_ID) {
      const p = LOCAL_PADS.find((x) => x.id === BINDING_PAD_ID);
      if (p) {
        p.hotkey = combo;
        tauriInvoke("soundpad_set_hotkey", { id: p.id, hotkey: combo });
      }
      BINDING_PAD_ID = null;
      renderSoundboard();
    } else if (BINDING_ACTION_ID) {
      PLAYER_HOTKEYS[BINDING_ACTION_ID] = combo;
      localStorage.setItem("sunclo2_hotkeys", JSON.stringify(PLAYER_HOTKEYS));
      BINDING_ACTION_ID = null;
      renderHotkeys();
    }
    syncAllGlobalHotkeys();
    toast(combo ? `Клавиша ${combo} назначена` : "Хоткей очищен");
    return;
  }
  if (document.activeElement && ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName)) return;
  if (e.code === "Space") {
    e.preventDefault();
    togglePlay();
    return;
  }
  const combo = (e.ctrlKey ? "Ctrl+" : "") + (e.altKey ? "Alt+" : "") + (e.shiftKey ? "Shift+" : "") + e.code;
  const hit = LOCAL_PADS.find((x) => x.hotkey === combo);
  if (hit) {
    e.preventDefault();
    playLocalPad(hit.id);
  }
});

initHome();
loadSavedSoundpad();
refreshTrackCacheInfo();
syncAllGlobalHotkeys();
checkAppUpdate();


// =========================================================================
// 11. Pitch / Slowed + Reverb / Nightcore, Таймер сна и Живой 3D-фон частиц
// =========================================================================
let FX_SPEED = parseFloat(localStorage.getItem("sunclo2_fx_speed") || "1.0") || 1.0;
let FX_REVERB = parseFloat(localStorage.getItem("sunclo2_fx_reverb") || "0.0") || 0.0;
let FX_VINYL = localStorage.getItem("sunclo2_fx_vinyl") !== "0";
let BG_PARTICLES_ON = localStorage.getItem("sunclo2_particles") !== "0";

function applyAudioFxToElements() {
  [document.getElementById("audMain"), document.getElementById("audPreload")].forEach((aud) => {
    if (!aud) return;
    try {
      aud.playbackRate = FX_SPEED;
      const preserve = !FX_VINYL;
      if ("preservesPitch" in aud) aud.preservesPitch = preserve;
      if ("webkitPreservesPitch" in aud) aud.webkitPreservesPitch = preserve;
      if ("mozPreservesPitch" in aud) aud.mozPreservesPitch = preserve;
    } catch (e) {}
  });
  if (eqWetGain && eqDryGain) {
    eqWetGain.gain.value = FX_REVERB * 0.85;
    eqDryGain.gain.value = 1.0 - FX_REVERB * 0.25;
  }
}

function syncFxUI() {
  const sr = document.getElementById("fxSpeedRange");
  const sl = document.getElementById("fxSpeedLbl");
  const rr = document.getElementById("fxReverbRange");
  const rl = document.getElementById("fxReverbLbl");
  const vt = document.getElementById("fxVinylToggle");
  if (sr) { sr.value = Math.round(FX_SPEED * 100); sr.style.setProperty("--val", ((FX_SPEED - 0.65) / 0.70 * 100) + "%"); }
  if (sl) sl.textContent = FX_SPEED.toFixed(2) + "x";
  if (rr) { rr.value = Math.round(FX_REVERB * 100); rr.style.setProperty("--val", (FX_REVERB * 100) + "%"); }
  if (rl) rl.textContent = Math.round(FX_REVERB * 100) + "%";
  if (vt) vt.checked = FX_VINYL;
}

function setAudioSpeed(val) {
  FX_SPEED = Math.max(0.65, Math.min(1.35, Number(val) || 1.0));
  localStorage.setItem("sunclo2_fx_speed", String(FX_SPEED));
  applyAudioFxToElements();
  syncFxUI();
}

function setReverbWet(val) {
  FX_REVERB = Math.max(0, Math.min(1, Number(val) || 0));
  localStorage.setItem("sunclo2_fx_reverb", String(FX_REVERB));
  if (FX_REVERB > 0.01) ensureEqConnected();
  applyAudioFxToElements();
  syncFxUI();
}

function setVinylMode(on) {
  FX_VINYL = !!on;
  localStorage.setItem("sunclo2_fx_vinyl", FX_VINYL ? "1" : "0");
  applyAudioFxToElements();
  syncFxUI();
}

function applyFxPreset(name) {
  document.querySelectorAll("[data-fx]").forEach((b) => b.classList.toggle("active", b.dataset.fx === name));
  if (name === "normal") { FX_SPEED = 1.0; FX_REVERB = 0.0; }
  else if (name === "slowed") { FX_SPEED = 0.85; FX_REVERB = 0.0; FX_VINYL = true; }
  else if (name === "slowreverb") { FX_SPEED = 0.84; FX_REVERB = 0.55; FX_VINYL = true; ensureEqConnected(); }
  else if (name === "nightcore") { FX_SPEED = 1.22; FX_REVERB = 0.0; FX_VINYL = true; }
  localStorage.setItem("sunclo2_fx_speed", String(FX_SPEED));
  localStorage.setItem("sunclo2_fx_reverb", String(FX_REVERB));
  localStorage.setItem("sunclo2_fx_vinyl", FX_VINYL ? "1" : "0");
  applyAudioFxToElements();
  syncFxUI();
  toast(name === "normal" ? "Эффекты сброшены" : `Эффект: ${name.toUpperCase()}`);
}

// Таймер сна с плавным затуханием громкости
let SLEEP_END_TS = 0;
let SLEEP_TICK = null;
let SLEEP_ORIG_VOL = 1.0;

function setSleepTimer(mins) {
  if (SLEEP_TICK) { clearInterval(SLEEP_TICK); SLEEP_TICK = null; }
  document.querySelectorAll("[data-sleep]").forEach((b) => b.classList.toggle("active", Number(b.dataset.sleep) === Number(mins)));
  const lbl = document.getElementById("sleepStatusLbl");
  if (!mins || mins <= 0) {
    SLEEP_END_TS = 0;
    if (lbl) lbl.textContent = "Таймер сна не активен";
    toast("Таймер сна выключен");
    return;
  }
  SLEEP_ORIG_VOL = activeAudio ? activeAudio.volume : 0.85;
  SLEEP_END_TS = Date.now() + mins * 60 * 1000;
  toast(`Таймер сна: ${mins} мин`);
  SLEEP_TICK = setInterval(() => {
    const leftMs = SLEEP_END_TS - Date.now();
    if (leftMs <= 0) {
      clearInterval(SLEEP_TICK); SLEEP_TICK = null; SLEEP_END_TS = 0;
      if (activeAudio) { activeAudio.pause(); activeAudio.volume = SLEEP_ORIG_VOL; }
      setPlayStateUI(false);
      if (lbl) lbl.textContent = "Таймер сна завершён (пауза)";
      document.querySelectorAll("[data-sleep]").forEach((b) => b.classList.toggle("active", Number(b.dataset.sleep) === 0));
      return;
    }
    if (leftMs < 15000 && activeAudio) {
      activeAudio.volume = Math.max(0.02, SLEEP_ORIG_VOL * (leftMs / 15000));
    }
    const sec = Math.ceil(leftMs / 1000);
    const m = Math.floor(sec / 60), s = sec % 60;
    if (lbl) lbl.textContent = `Осталось до паузы: ${m}:${s < 10 ? "0" : ""}${s}`;
  }, 500);
}

// Живой 3D-фон вращающихся частиц + спектр в правой панели
function toggleBgParticles(on) {
  BG_PARTICLES_ON = !!on;
  localStorage.setItem("sunclo2_particles", BG_PARTICLES_ON ? "1" : "0");
  const cv = document.getElementById("bgParticles");
  if (cv) cv.style.display = BG_PARTICLES_ON ? "block" : "none";
}

(function initParticles3D() {
  const cv = document.getElementById("bgParticles");
  if (!cv) return;
  const pt = document.getElementById("particlesToggle");
  if (pt) pt.checked = BG_PARTICLES_ON;
  cv.style.display = BG_PARTICLES_ON ? "block" : "none";
  syncFxUI();
  applyAudioFxToElements();

  const ctx = cv.getContext("2d");
  const N = 220;
  const pts = [];
  for (let i = 0; i < N; i++) {
    const phi = Math.acos(1 - 2 * (i + 0.5) / N);
    const theta = Math.PI * (1 + Math.sqrt(5)) * i;
    pts.push({
      x: Math.sin(phi) * Math.cos(theta),
      y: Math.sin(phi) * Math.sin(theta),
      z: Math.cos(phi),
      s: 1.1 + (i % 4) * 0.55,
      ring: i % 9 === 0,
    });
  }
  const freqBuf = new Uint8Array(64);
  const smoothWave = new Float32Array(33);
  let ang = 0;
  let tilt = 0;
  let smoothBass = 0;

  function resize() {
    cv.width = window.innerWidth;
    cv.height = window.innerHeight;
  }
  resize();
  window.addEventListener("resize", resize);

  function frame() {
    requestAnimationFrame(frame);
    if (document.documentElement.classList.contains("hud-mode") || document.documentElement.classList.contains("mini-mode")) return;

    const playing = document.body.classList.contains("is-playing");
    const nowT = Date.now() * 0.001;
    let rawBass = 0;
    if (eqAnalyser) {
      eqAnalyser.getByteFrequencyData(freqBuf);
      for (let i = 0; i < 8; i++) rawBass += freqBuf[i];
      rawBass = rawBass / (8 * 255);
    } else if (playing) {
      rawBass = 0.28 + 0.18 * Math.pow(0.5 + 0.5 * Math.sin(nowT * 5.2), 2);
    }
    smoothBass += (rawBass - smoothBass) * 0.16;

    // 1. Audio-Reactive 3D Morphing Energy Core + 3 Orbital Neon Wave Rings + Neural Links
    if (BG_PARTICLES_ON) {
      const w = cv.width, h = cv.height;
      ctx.clearRect(0, 0, w, h);
      // Compact aesthetic 3D core & orbital rings
      const cx = w * 0.54, cy = h * 0.48;
      const R = Math.min(w, h) * (0.19 + smoothBass * 0.065);

      // Deep reactive aurora core
      const nebula = ctx.createRadialGradient(cx, cy, R * 0.04, cx, cy, R * 1.55);
      nebula.addColorStop(0, `rgba(125,211,252,${(0.09 + smoothBass * 0.14).toFixed(3)})`);
      nebula.addColorStop(0.45, `rgba(196,181,253,${(0.05 + smoothBass * 0.09).toFixed(3)})`);
      nebula.addColorStop(0.8, `rgba(244,174,224,${(0.022 + smoothBass * 0.045).toFixed(3)})`);
      nebula.addColorStop(1, "rgba(0,0,0,0)");
      ctx.fillStyle = nebula;
      ctx.fillRect(0, 0, w, h);

      ang += 0.003 + smoothBass * 0.011;
      tilt = Math.sin(nowT * 0.35) * 0.36;
      const ca = Math.cos(ang), sa = Math.sin(ang);
      const ct = Math.cos(tilt), st = Math.sin(tilt);

      // 3 tilted 3D audio-reactive orbital neon wave rings
      const rings = [
        { rad: 1.18, tiltX: 1.05, tiltZ: 0.35, speed: 0.75, col: `rgba(125,211,252,${(0.24 + smoothBass * 0.40).toFixed(2)})` },
        { rad: 1.32, tiltX: -0.92, tiltZ: -0.48, speed: -0.55, col: `rgba(196,181,253,${(0.20 + smoothBass * 0.36).toFixed(2)})` },
        { rad: 1.46, tiltX: 0.62, tiltZ: 0.88, speed: 0.42, col: `rgba(244,174,224,${(0.16 + smoothBass * 0.32).toFixed(2)})` },
      ];
      for (let ri = 0; ri < rings.length; ri++) {
        const rg = rings[ri];
        const segs = 72;
        const cX = Math.cos(rg.tiltX + Math.sin(nowT * 0.4 + ri) * 0.18);
        const sX = Math.sin(rg.tiltX + Math.sin(nowT * 0.4 + ri) * 0.18);
        const cZ = Math.cos(rg.tiltZ + nowT * 0.12 * (ri % 2 ? -1 : 1));
        const sZ = Math.sin(rg.tiltZ + nowT * 0.12 * (ri % 2 ? -1 : 1));
        ctx.strokeStyle = rg.col;
        ctx.lineWidth = 1.4 + smoothBass * 1.6;
        ctx.beginPath();
        for (let k = 0; k <= segs; k++) {
          const a0 = (k / segs) * Math.PI * 2 + nowT * rg.speed;
          const bin = (k * 2 + ri * 7) % 32;
          const fv = eqAnalyser ? ((freqBuf[bin] || 0) / 255) : (playing ? (0.3 + 0.3 * Math.sin(nowT * 5 + k * 0.4 + ri)) : 0.04);
          const rr = R * rg.rad * (1 + (fv * 0.22 + smoothBass * 0.12) * Math.sin(k * 0.5 + nowT * 3.5));
          let x0 = Math.cos(a0) * rr, y0 = Math.sin(a0) * rr, z0 = 0;
          // Rotate X then Z
          const y1 = y0 * cX - z0 * sX;
          const z1 = y0 * sX + z0 * cX;
          const x2 = x0 * cZ - y1 * sZ;
          const y2 = x0 * sZ + y1 * cZ;
          const persp = 2.6 / (2.6 - (z1 / Math.max(1, R)) * 0.45);
          const sx = cx + x2 * persp;
          const sy = cy + y2 * persp;
          if (k === 0) ctx.moveTo(sx, sy);
          else ctx.lineTo(sx, sy);
        }
        ctx.stroke();
      }

      // Morphing 3D neural core points + constellation lines on front hemisphere
      const frontPts = [];
      for (let i = 0; i < N; i++) {
        const p = pts[i];
        const rx = p.x * ca - p.z * sa;
        const rz0 = p.x * sa + p.z * ca;
        const ry = p.y * ct - rz0 * st;
        const rz = p.y * st + rz0 * ct;
        const persp = 2.5 / (2.5 - rz * 0.9);
        const fBin = eqAnalyser ? ((freqBuf[(i % 24) + 1] || 0) / 255) : (playing ? (0.28 + 0.22 * Math.sin(nowT * 4.5 + i * 0.35)) : 0.03);
        const morph = 1 + (Math.sin(nowT * 3.2 + p.y * 4.5 + p.x * 3.0) * 0.14 + fBin * 0.34) * (0.35 + smoothBass * 1.4);
        const sx = cx + rx * R * morph * persp;
        const sy = cy + ry * R * morph * persp;
        const alpha = Math.max(0.06, Math.min(0.86, (rz + 1.1) * 0.32 + smoothBass * 0.28 + fBin * 0.22));
        const col = (i % 5 === 0)
          ? `rgba(244,174,224,${alpha.toFixed(2)})`
          : (i % 3 === 0 ? `rgba(196,181,253,${alpha.toFixed(2)})` : `rgba(125,211,252,${alpha.toFixed(2)})`);
        ctx.fillStyle = col;
        ctx.beginPath();
        ctx.arc(sx, sy, p.s * persp * (1 + smoothBass * 0.55 + fBin * 0.3), 0, 6.283);
        ctx.fill();
        if (rz > 0.35 && frontPts.length < 44) frontPts.push([sx, sy]);
      }

      // Subtle glowing neural links between nearby front points
      ctx.strokeStyle = `rgba(125,211,252,${(0.08 + smoothBass * 0.18).toFixed(2)})`;
      ctx.lineWidth = 1;
      ctx.beginPath();
      const maxD2 = (R * 0.42) * (R * 0.42);
      for (let i = 0; i < frontPts.length; i++) {
        for (let j = i + 1; j < frontPts.length; j++) {
          const dx = frontPts[i][0] - frontPts[j][0];
          const dy = frontPts[i][1] - frontPts[j][1];
          if (dx * dx + dy * dy < maxD2) {
            ctx.moveTo(frontPts[i][0], frontPts[i][1]);
            ctx.lineTo(frontPts[j][0], frontPts[j][1]);
          }
        }
      }
      ctx.stroke();
    }

    // 2. Pro symmetric glowing Bezier spectrum curve in right Now Playing panel
    const wcv = document.getElementById("drWaveCanvas");
    if (wcv && !wcv.closest(".hide")) {
      const wctx = wcv.getContext("2d");
      const ww = wcv.width, wh = wcv.height;
      wctx.clearRect(0, 0, ww, wh);
      const mid = 16; // symmetric center index (0..32)
      const hasRealFft = eqAnalyser && rawBass > 0.005;

      for (let i = 0; i <= 32; i++) {
        const distFromCenter = Math.abs(i - mid) / mid; // 0 at center, 1 at edges
        const env = Math.pow(Math.cos(distFromCenter * Math.PI * 0.5), 1.35); // smooth bell window
        let target = 0.04;
        if (hasRealFft) {
          // Map center -> bass/low-mid, edges -> highs, with logarithmic boost
          const bin = Math.min(48, Math.floor(Math.pow(distFromCenter, 1.4) * 34) + 1);
          const v = (freqBuf[bin] || 0) / 255;
          const v2 = (freqBuf[Math.min(63, bin + 2)] || 0) / 255;
          target = Math.min(1, (v * 0.7 + v2 * 0.45) * (0.7 + distFromCenter * 0.65)) * env;
        } else if (playing) {
          const w1 = Math.sin(nowT * 4.4 + i * 0.42) * 0.5 + 0.5;
          const w2 = Math.cos(nowT * 6.8 - i * 0.31) * 0.5 + 0.5;
          target = (0.14 + 0.68 * w1 * w2) * env;
        } else {
          target = (0.04 + 0.03 * Math.sin(nowT * 1.8 + i * 0.35)) * env;
        }
        smoothWave[i] += (target - smoothWave[i]) * 0.22;
      }

      const baseY = wh - 8;
      const ptsXY = [];
      for (let i = 0; i <= 32; i++) {
        ptsXY.push({ x: (i / 32) * ww, y: baseY - smoothWave[i] * (wh - 16) });
      }

      // Soft gradient fill under the glowing curve
      const fillGrad = wctx.createLinearGradient(0, 4, 0, baseY);
      fillGrad.addColorStop(0, "rgba(196, 181, 253, 0.28)");
      fillGrad.addColorStop(0.6, "rgba(125, 211, 252, 0.10)");
      fillGrad.addColorStop(1, "rgba(125, 211, 252, 0.0)");
      wctx.beginPath();
      wctx.moveTo(0, baseY);
      wctx.lineTo(ptsXY[0].x, ptsXY[0].y);
      for (let i = 0; i < ptsXY.length - 1; i++) {
        const xc = (ptsXY[i].x + ptsXY[i + 1].x) * 0.5;
        const yc = (ptsXY[i].y + ptsXY[i + 1].y) * 0.5;
        wctx.quadraticCurveTo(ptsXY[i].x, ptsXY[i].y, xc, yc);
      }
      wctx.lineTo(ww, baseY);
      wctx.closePath();
      wctx.fillStyle = fillGrad;
      wctx.fill();

      // Glowing neon stroke
      const strokeGrad = wctx.createLinearGradient(0, 0, ww, 0);
      strokeGrad.addColorStop(0, "rgba(125, 211, 252, 0.25)");
      strokeGrad.addColorStop(0.25, "#7DD3FC");
      strokeGrad.addColorStop(0.5, "#E0E7FF");
      strokeGrad.addColorStop(0.75, "#F4AEE0");
      strokeGrad.addColorStop(1, "rgba(244, 174, 224, 0.25)");
      wctx.save();
      wctx.strokeStyle = strokeGrad;
      wctx.lineWidth = 2.4;
      wctx.shadowColor = "rgba(125, 211, 252, 0.75)";
      wctx.shadowBlur = 10;
      wctx.beginPath();
      wctx.moveTo(ptsXY[0].x, ptsXY[0].y);
      for (let i = 0; i < ptsXY.length - 1; i++) {
        const xc = (ptsXY[i].x + ptsXY[i + 1].x) * 0.5;
        const yc = (ptsXY[i].y + ptsXY[i + 1].y) * 0.5;
        wctx.quadraticCurveTo(ptsXY[i].x, ptsXY[i].y, xc, yc);
      }
      wctx.lineTo(ptsXY[ptsXY.length - 1].x, ptsXY[ptsXY.length - 1].y);
      wctx.stroke();
      wctx.restore();

      // Subtle baseline
      wctx.fillStyle = "rgba(255,255,255,0.08)";
      wctx.fillRect(0, baseY, ww, 1);
    }
  }
  requestAnimationFrame(frame);
})();


// Синхронизация ползунков, громкости и горячих клавиш F / Esc для Полноэкранного караоке (#zenOverlay)
(function initZenControls() {
  const zSeek = document.getElementById("zenSeek");
  const zVol = document.getElementById("zenVol");
  if (zSeek) {
    zSeek.addEventListener("input", () => {
      if (activeAudio && activeAudio.duration > 0) {
        const pct = Number(zSeek.value) / 10;
        zSeek.style.setProperty("--val", pct + "%");
        activeAudio.currentTime = (pct / 100) * activeAudio.duration;
      }
    });
  }
  if (zVol) {
    zVol.addEventListener("input", () => {
      const pct = Number(zVol.value);
      zVol.style.setProperty("--val", pct + "%");
      const v = pct / 100;
      activeAudio.volume = v; preloadAudio.volume = v;
      if (secMusicAudio) secMusicAudio.volume = v;
      const mv = document.getElementById("volSlider");
      if (mv) { mv.value = pct; mv.style.setProperty("--val", pct + "%"); }
      const vl = document.getElementById("volPctLbl");
      if (vl) vl.textContent = pct + "%";
    });
  }
  setInterval(() => {
    if (activeAudio && !activeAudio.paused && activeAudio.duration > 0 && LRC_LINES.length) {
      updateActiveLyric(activeAudio.currentTime);
    }
    const el = document.getElementById("zenOverlay");
    if (!el || !el.classList.contains("open")) return;
    syncZenTrackUI();
    if (activeAudio && activeAudio.duration > 0) {
      const pct = (activeAudio.currentTime / activeAudio.duration) * 100;
      if (zSeek) { zSeek.value = Math.round(pct * 10); zSeek.style.setProperty("--val", pct + "%"); }
      const zc = document.getElementById("zenCur"); if (zc) zc.textContent = fmtTime(activeAudio.currentTime);
      const zd = document.getElementById("zenDur"); if (zd) zd.textContent = fmtTime(activeAudio.duration);
    }
    if (zVol) {
      const vp = Math.round((activeAudio ? activeAudio.volume : 0.85) * 100);
      zVol.value = vp; zVol.style.setProperty("--val", vp + "%");
    }
  }, 100);

  window.addEventListener("keydown", (e) => {
    const tag = (e.target && e.target.tagName) || "";
    if (tag === "INPUT" || tag === "TEXTAREA" || e.ctrlKey || e.altKey || e.metaKey) return;
    if (e.code === "KeyF") {
      e.preventDefault();
      toggleZenMode();
    } else if (e.key === "Escape") {
      const el = document.getElementById("zenOverlay");
      if (el && el.classList.contains("open")) toggleZenMode(false);
    }
  });
})();
