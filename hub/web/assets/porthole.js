/* Porthole ported from Airlock hub/assets/airlock-return.js.
 * Floating/corner/native placement, pointer drag, persisted position, menu and Peek
 * retain the source behavior. StationDesk supplies its O3 mark and API routes.
 */
(function () {
  "use strict";
  function t(en, ko) {
    if (window.StationDeskI18n) return window.StationDeskI18n.t(en, ko);
    try { return localStorage.getItem("stationdesk-language") === "ko" ? ko : en; }
    catch (_) { return en; }
  }
  // How an account row reads. The Porthole runs alone on app pages, so this is the one
  // copy; the hub's account list (accounts.js) reads it from here, including inside the
  // panel iframe, which is why it is published before the iframe guard below.
  var ACCOUNT_AGENTS = [["claude", "Claude Code", "C"], ["codex", "Codex", "Cx"], ["opencode", "OpenCode", "O"], ["agy", "agy", "a"]];
  function accountIdentity(row) {
    var text = row.id === "claude" ? [row.plan, row.email].filter(Boolean).join(" · ") :
      row.id === "codex" ? (row.method === "ChatGPT" ? t("ChatGPT account", "ChatGPT 계정") : row.method === "API key" ? t("API key", "API 키") : "") :
      row.id === "opencode" && row.credentials ? (row.providers && row.providers.length ? row.providers.join(" · ") :
        t(row.credentials + " API key" + (row.credentials === 1 ? "" : "s"), "API 키 " + row.credentials + "개")) : "";
    return text || t("Signed in", "로그인됨");
  }
  function accountDescribe(row, known) {
    if (row.status === "logged_in") return { text: accountIdentity(row), tone: "in" };
    if (row.status === "logged_out" && (known || []).indexOf(row.id) >= 0)
      return { text: t("Signed out · sign in again", "로그아웃됨 · 다시 로그인해 주세요"), tone: "alert" };
    if (row.status === "logged_out") return { text: t("Not signed in", "로그인 안 됨"), tone: "out" };
    if (row.status === "unsupported") return { text: t("Status is shown inside agy", "상태는 agy 안에서 보입니다"), tone: "none" };
    if (row.status === "not_installed") return { text: t("Not installed", "설치되지 않음"), tone: "none" };
    return { text: t("Could not check status", "상태를 확인하지 못했습니다"), tone: "none" };
  }
  function accountSummary(info) {
    var known = info.known || [], agents = info.agents || [];
    var bad = agents.filter(function (r) { return accountDescribe(r, known).tone === "alert"; }).length;
    var signed = agents.filter(function (r) { return r.status === "logged_in"; }).length;
    return bad ? { text: t(bad + " need sign-in again", bad + "개 다시 로그인 필요"), alert: true }
      : { text: t(signed + " signed in", signed + "개 로그인됨"), alert: false };
  }
  window.StationDeskAccountText = { agents: ACCOUNT_AGENTS, identity: accountIdentity,
                                    describe: accountDescribe, summary: accountSummary };
  var ID = "stationdesk-porthole";
  if (window.top !== window.self) return;          // hidden inside iframes/previews
  if (document.getElementById(ID)) return;
  var mode = "floating";
  var targetSelector = "#stationdesk-slot";
  var anchor = "bottom-right";
  var wantMenu = true;
  var accountBase = "";
  var secretBase = "";
  var wantSecret = true;
  function baseUrl(v) { return String(v).replace(/\/+$/, "") + "/"; }
  var wantBadge = true;
  var peekNormalMs = 15000, peekUrgentMs = 90000;
  try {
    var self = document.currentScript ||
      document.querySelector('script[src*="/porthole.js"], script[src*="/stationdesk-porthole.js"]');
    if (self && self.dataset) {
      if (self.dataset.mode === "corner" || self.dataset.mode === "native") mode = self.dataset.mode;
      if (self.dataset.target) targetSelector = self.dataset.target;
      if (self.dataset.anchor === "bottom-left") anchor = "bottom-left";
      if (self.dataset.menu === "1") wantMenu = true;
      if (self.dataset.accountPanel) accountBase = baseUrl(self.dataset.accountPanel);
      if (self.dataset.secretPanel) secretBase = baseUrl(self.dataset.secretPanel);
      if (self.dataset.secret === "0") wantSecret = false;
      if (self.dataset.badge === "0") wantBadge = false;
      peekNormalMs = stationdeskPeekDuration(self.dataset.peekNormalMs, 15000);
      peekUrgentMs = stationdeskPeekDuration(self.dataset.peekUrgentMs, 90000, 90000);
    }
  } catch (e) {}
  var useMenu = wantMenu;
  var HUB = baseUrl(self && self.dataset.hubUrl || location.origin);
  accountBase = accountBase || HUB + "accounts/";
  secretBase = wantSecret ? secretBase || HUB + "devterm/secret.html" : "";   // the form alone, no terminal
  var UNREAD_URL = "/monitor/api/owner/messages/preview";
  var ALERT_URL = wantBadge ? "/accounts/status.json" : "";
  var sessionScoped = self && self.dataset.accountScope === "session";
  var POLL_MS = 30000;
  var POS_KEY = "stationdesk:btn-pos-v1";
  function stationdeskResolveSlot(doc, selector) {
    try { return doc.querySelector(selector); } catch (_) { return null; }
  }
  function stationdeskIsCloseMessage(data) { return data === "stationdesk-panel-close"; }
  function stationdeskPeekDuration(value, fallback, cap) {
    var ms = Number(value);
    return Number.isFinite(ms) && ms > 0 ? Math.min(ms, cap || Infinity) : fallback;
  }
  function stationdeskPeekTime(card) { return card.peek_at || card.last_at; }
  function stationdeskPeekCompare(a, b) {
    var at = stationdeskPeekTime(a), bt = stationdeskPeekTime(b);
    if (at !== bt) return at < bt ? -1 : 1;
    return a.card_id === b.card_id ? 0 : a.card_id < b.card_id ? -1 : 1;
  }
  function stationdeskSelectPeeks(messages, seen, pending) {
    if (!seen) {
      seen = { last_at: "", card_id: "" };
      messages.forEach(function (card) {
        if (stationdeskPeekCompare(card, seen) > 0) seen = { last_at: stationdeskPeekTime(card), card_id: card.card_id };
      });
      return { seen: seen, cards: [] };
    }
    var cards = pending.slice();
    messages.forEach(function (card) {
      if (card.peek !== true || card.read_at || stationdeskPeekCompare(card, seen) <= 0) return;
      if (!cards.some(function (queued) { return stationdeskPeekCompare(card, queued) === 0; })) cards.push(card);
    });
    cards.sort(function (a, b) {
      return Number(b.level === "urgent") - Number(a.level === "urgent") || stationdeskPeekCompare(a, b);
    });
    return { seen: seen, cards: cards };
  }
  var FLOAT_SIZE = 44, CORNER_SIZE = 40, NATIVE_SIZE = 30, EDGE = 8, DRAG = 6;
  var BADGE_OVERHANG = 5;
  var SIZE = mode === "corner" ? CORNER_SIZE : mode === "native" ? NATIVE_SIZE : FLOAT_SIZE;

  var btn = document.createElement("button");
  btn.id = ID;
  btn.type = "button";
  btn.setAttribute("aria-label", t("Porthole — messages and tools", "포트홀 — 메시지와 도구"));
  var S = btn.style;                                 // inline styles = isolated from app CSS
  S.position = "fixed";
  S.zIndex = "2147483000";
  S.width = S.height = SIZE + "px";
  S.margin = S.padding = "0";
  S.border = "none";
  S.cursor = "pointer";
  S.display = "flex";
  S.alignItems = S.justifyContent = "center";
  S.boxShadow = "0 2px 10px rgba(0,0,0,.35), 0 0 0 1px rgba(255,255,255,.14)";
  S.opacity = "0.9";
  S.touchAction = "none";
  S.webkitTapHighlightColor = "transparent";
  S.webkitUserSelect = S.userSelect = "none";
  S.transition = "opacity .15s ease";
  S.background = "#1F2937";
  S.color = "#F5F0E8";

  if (mode === "native") {
    S.borderRadius = "8px";
    S.position = "relative";
    S.zIndex = "auto";
    S.boxShadow = "none";
  } else if (mode === "corner") {
    S.borderRadius = "11px";
  } else {
    S.borderRadius = "12px";
  }
  var lg = document.createElement("span");
  lg.setAttribute("aria-hidden", "true");
  lg.style.cssText = "display:block;width:32px;height:32px;--bg:#1F2937;--accent:#E4572E";
  lg.innerHTML = `<svg viewBox="0 0 64 64" aria-hidden="true"><defs><clipPath id="stationdesk-porthole-front"><rect x="-10" y="32" width="84" height="40"/></clipPath></defs>
  <g transform="rotate(-14 32 32)"><ellipse cx="32" cy="32" rx="30" ry="9" fill="none" stroke="currentColor" stroke-width="3"/><circle class="moving" r="3.6" fill="var(--accent)"/></g>
  <rect x="11" y="15" width="42" height="34" rx="6" fill="var(--bg)" stroke="currentColor" stroke-width="4"/><rect x="17" y="21" width="16" height="22" rx="2" fill="currentColor"/><path d="M20.5 27.5 L25 32 L20.5 36.5" fill="none" stroke="var(--bg)" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><rect x="37" y="21" width="10" height="9.5" rx="2" fill="currentColor"/><rect x="37" y="33.5" width="10" height="9.5" rx="2" fill="currentColor"/>
  <g transform="rotate(-14 32 32)"><path d="M2 32 A30 9 0 0 0 62 32" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round"/><circle class="still" cx="58.2" cy="36.2" r="4.2" fill="var(--accent)" stroke="var(--bg)" stroke-width="2" paint-order="stroke"/><g clip-path="url(#stationdesk-porthole-front)"><circle class="moving" r="3.6" fill="var(--accent)" stroke="var(--bg)" stroke-width="2" paint-order="stroke"/></g></g></svg>`;
  lg.querySelector('svg').style.cssText = "width:100%;height:100%;overflow:visible";
  var movingDots = lg.querySelectorAll('.moving'), stillDot = lg.querySelector('.still');
  movingDots.forEach(function(dot) {
    dot.style.cssText = "display:none;offset-path:path('M2 32 A30 9 0 0 0 62 32 A30 9 0 0 0 2 32')";
  });
  var orbitAnimations = [], orbitDuration = 0;
  var reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
  function motion() {
    var notice = selectedNotice;
    var duration = reducedMotion.matches || !lg.animate ? 0 : notice && notice.level === 'crit' ? 2000 : (notice || peekEl) ? 6000 : 0;
    if (duration === orbitDuration) return;
    orbitDuration = duration;
    orbitAnimations.forEach(function(animation) { animation.cancel(); });
    orbitAnimations = [];
    stillDot.style.display = duration ? 'none' : '';
    movingDots.forEach(function(dot) {
      dot.style.display = duration ? '' : 'none';
      if (duration && dot.animate) orbitAnimations.push(dot.animate([{offsetDistance:'0%'},{offsetDistance:'100%'}], {duration:duration,iterations:Infinity}));
    });
  }
  reducedMotion.addEventListener('change', motion);
  btn.appendChild(lg);

  function clamp(v, lo, hi) { return Math.max(lo, Math.min(hi, v)); }
  var safeArea = { top: 0, right: 0, bottom: 0, left: 0 };
  function readSafeArea() {
    var probe = document.createElement("div");
    probe.style.cssText = "position:fixed;inset:0;visibility:hidden;pointer-events:none;" +
      "padding-top:env(safe-area-inset-top,0px);" +
      "padding-right:env(safe-area-inset-right,0px);" +
      "padding-bottom:env(safe-area-inset-bottom,0px);" +
      "padding-left:env(safe-area-inset-left,0px);";
    var root = document.body || document.documentElement;
    if (!root) return;
    try {
      root.appendChild(probe);
      var cs = window.getComputedStyle(probe);
      safeArea.top = parseFloat(cs.paddingTop) || 0;
      safeArea.right = parseFloat(cs.paddingRight) || 0;
      safeArea.bottom = (parseFloat(cs.paddingBottom) || 0) +
        Math.max(0, parseFloat(window.getComputedStyle(document.documentElement)
          .getPropertyValue("--stationdesk-porthole-bottom")) || 0);
      safeArea.left = parseFloat(cs.paddingLeft) || 0;
    } catch (e) {
      safeArea = { top: 0, right: 0, bottom: 0, left: 0 };
    } finally {
      if (probe.parent) probe.remove();
      else if (probe.parentNode) probe.parentNode.removeChild(probe);
    }
  }
  function applyXY(x, y) {
    var minX = safeArea.left + EDGE;
    var minY = safeArea.top + EDGE + BADGE_OVERHANG;
    var maxX = window.innerWidth - safeArea.right - SIZE - EDGE - BADGE_OVERHANG;
    var maxY = window.innerHeight - safeArea.bottom - SIZE - EDGE;
    S.left = clamp(x, minX, maxX) + "px";
    S.top = clamp(y, minY, maxY) + "px";
    S.right = S.bottom = "auto";
    positionPeek();
  }
  function anchorCorner() {                            // corner = top-left (respect safe-area)
    S.left = "calc(env(safe-area-inset-left, 0px) + 12px)";
    S.top = "calc(env(safe-area-inset-top, 0px) + 12px)";
    S.right = S.bottom = "auto";
  }
  function anchorFloatDefault() {                      // floating with no saved pos
    if (anchor === "bottom-right") {
      S.right = "calc(env(safe-area-inset-right, 0px) + 14px)";
      S.left = "auto";
    } else {
      S.left = "calc(env(safe-area-inset-left, 0px) + 14px)";
      S.right = "auto";
    }
    S.bottom = (safeArea.bottom + 20) + "px";
    S.top = "auto";
  }
  readSafeArea();
  var placed = false;                                // positioned via top/left (dragged/restored)
  if (mode === "corner") {
    anchorCorner();
  } else if (mode === "floating") {
    (function restore() {
      var p = null;
      try {
        var raw = localStorage.getItem(POS_KEY);
        p = JSON.parse(raw || "null");
      } catch (e) {}
      if (p && typeof p.x === "number" && typeof p.y === "number") { applyXY(p.x, p.y); placed = true; }
      else anchorFloatDefault();
    })();
  }
  var badge = document.createElement("span");
  var B = badge.style;
  B.position = "absolute";
  B.top = "-5px";
  B.right = "-5px";
  B.minWidth = "18px";
  B.height = "18px";
  B.boxSizing = "border-box";
  B.padding = "0 5px";
  B.borderRadius = "9px";
  B.background = "#6b7280";                           // grey circle (mark is light on green)
  B.color = "#fff";
  B.font = "700 11px/18px -apple-system, system-ui, sans-serif";
  B.textAlign = "center";
  B.letterSpacing = "0";
  B.boxShadow = "0 0 0 2px rgba(0,0,0,.28)";
  B.pointerEvents = "none";
  B.display = "none";                                 // hidden by default (0 / non-owner / error)
  if (mode === "native") {
    B.top = B.right = "-4px";
    B.minWidth = B.height = "15px";
    B.padding = "0 4px";
    B.borderRadius = "8px";
    B.font = "700 9.5px/15px -apple-system, system-ui, sans-serif";
  }
  badge.setAttribute("aria-hidden", "true");
  btn.appendChild(badge);

  var unreadCount = 0;
  function setUnread(n) {
    unreadCount = Math.max(0, Number(n) || 0);
    n = unreadCount;
    if (n > 0) {
      badge.textContent = n > 99 ? "99+" : String(n);
      badge.style.display = "block";
    } else {
      badge.style.display = "none";
    }
    describeButton();
  }
  function describeButton() {
    var notice = selectedNotice;
    var label = unreadCount
      ? t("Porthole, " + unreadCount + " needs action", "포트홀, 확인할 메시지 " + unreadCount + "개")
      : t("Porthole — messages and tools", "포트홀 — 메시지와 도구");
    if (notice) label += " · " + noticeText(notice);
    btn.setAttribute("aria-label", label);
  }
  function pollUnread() {
    fetch(UNREAD_URL, { cache: "no-store" })
      .then(function (r) {
        if (r.status === 403 || r.status === 404) { setUnread(0); return null; }
        if (!r.ok) return undefined;                  // unexpected status — see below
        return r.json();
      })
      .then(function (d) {
        if (d === null) return;                       // handled above (403/404)
        if (d === undefined) return;                  // unexpected status — keep last known
        setUnread(d && (d.counts ? d.counts.unread : d.unread_count) || 0);
        window.dispatchEvent(new CustomEvent("stationdesk:messages", {detail:d}));
        if (d && Array.isArray(d.messages)) receivePeeks(d.messages);
      })
      .catch(function () {});                          // network / bad JSON — keep last known
  }
  var PEEK_KEY = "stationdesk:peek-seen-v1";
  var PEEK_WIDTH = 420;                               // desktop width; max-width shrinks it on phones
  var peekSeen = null, peekQueue = [], peekEl = null, peekTimer = null;
  try {
    var savedPeek = JSON.parse(localStorage.getItem(PEEK_KEY));
    if (savedPeek && typeof savedPeek.last_at === "string" && typeof savedPeek.card_id === "string") peekSeen = savedPeek;
  } catch (e) {}
  function savePeekSeen(seen) {
    peekSeen = { last_at: stationdeskPeekTime(seen), card_id: seen.card_id };
    try { localStorage.setItem(PEEK_KEY, JSON.stringify(peekSeen)); } catch (e) {}
  }
  function receivePeeks(messages) {
    var next = stationdeskSelectPeeks(messages, peekSeen, peekQueue);
    if (!peekSeen) savePeekSeen(next.seen);
    peekQueue = next.cards;
    showNextPeek();
  }
  function positionPeek() {
    if (!peekEl) return;
    var r = btn.getBoundingClientRect();
    var minX = safeArea.left + EDGE, minY = safeArea.top + EDGE;
    var maxX = window.innerWidth - safeArea.right - EDGE - peekEl.offsetWidth;
    var maxY = window.innerHeight - safeArea.bottom - EDGE - peekEl.offsetHeight;
    var top = r.top - peekEl.offsetHeight - EDGE;
    if (top < minY) top = r.bottom + EDGE;
    peekEl.style.left = clamp(r.left, minX, maxX) + "px";
    peekEl.style.top = clamp(top, minY, maxY) + "px";
  }
  function closePeek() {
    clearTimeout(peekTimer);
    peekTimer = null;
    if (peekEl) { peekEl.remove(); peekEl = null; }
    motion();
    showNextPeek();
  }
  function showNextPeek() {
    if (peekEl || !peekQueue.length) return;
    var card = peekQueue.shift(), urgent = card.level === "urgent";
    var duration = urgent ? peekUrgentMs : peekNormalMs;
    var bubble = document.createElement("div");
    bubble.setAttribute("aria-label", urgent ? "Urgent Peek" : "Peek");
    bubble.style.cssText = "position:fixed;z-index:2147483050;display:flex;align-items:center;" +
      "box-sizing:border-box;width:" + PEEK_WIDTH + "px;max-width:calc(100vw - 16px - env(safe-area-inset-left, 0px) - env(safe-area-inset-right, 0px));" +
      "background:#202431;border:1px solid #3a4254;border-left:4px solid #E4572E;border-radius:10px;overflow:hidden;" +
      "box-shadow:0 8px 24px rgba(0,0,0,.4);" + (urgent ? "border-left:4px solid #e05a5a;" : "");
    var content = menuRow(String(card.title || "").split(/\r?\n/)[0],
      String(card.body || "").replace(/\s+/g, " ").trim(), function () { closePeek(); openInbox(); });
    content.style.flex = "1";
    content.style.minWidth = "0";
    content.style.width = "auto";
    if (content.children[0]) {
      content.children[0].style.cssText += ";white-space:nowrap;overflow:hidden;text-overflow:ellipsis;";
    }
    if (content.children[1]) {
      content.children[1].style.cssText += ";color:#c3c9d4;display:-webkit-box;-webkit-box-orient:vertical;" +
        "-webkit-line-clamp:2;line-clamp:2;overflow:hidden;";
    }
    var x = document.createElement("button");
    x.type = "button"; x.textContent = "✕"; x.setAttribute("aria-label", t("Close Peek", "미리보기 닫기"));
    x.style.cssText = "flex:0 0 36px;height:36px;margin:4px;border:0;border-radius:8px;" +
      "background:#3a4254;color:#fff;font:16px/1 system-ui,sans-serif;cursor:pointer;";
    x.addEventListener("click", function (e) { e.preventDefault(); e.stopPropagation(); closePeek(); });
    bubble.appendChild(content); bubble.appendChild(x);
    var progress = null;
    if (urgent) {
      progress = document.createElement("div");
      progress.setAttribute("aria-hidden", "true");
      progress.style.cssText = "position:absolute;bottom:0;left:0;right:0;height:3px;background:#e05a5a;transform-origin:left;";
      bubble.appendChild(progress);
    }
    (document.body || document.documentElement).appendChild(bubble);
    peekEl = bubble;
    motion();
    positionPeek();
    if (stationdeskPeekCompare(card, peekSeen) > 0) savePeekSeen(card);
    peekTimer = setTimeout(closePeek, duration);
    if (progress && progress.animate) progress.animate([{ transform: "scaleX(1)" }, { transform: "scaleX(0)" }],
      { duration: duration, fill: "forwards" });
  }
  function refreshPlacement() {
    readSafeArea();
    if (mode === "floating") {
      if (placed) {
        var r = btn.getBoundingClientRect();
        applyXY(r.left, r.top);
      } else anchorFloatDefault();
    }
    positionPeek();
    positionMenu();
  }
  window.addEventListener("resize", refreshPlacement);
  window.addEventListener("stationdesk:layout-changed", refreshPlacement);
  window.addEventListener("scroll", positionPeek, true);
  var RING_BASE = S.boxShadow;
  var alertInfo = null, alertRequest = 0, selectedNotice = null;
  function sessionAccountAgent() {
    var agent = document.documentElement.dataset.stationdeskAccountAgent;
    return agent && Object.hasOwn(NOTICE_NAMES, agent) ? agent : null;
  }
  function selectNotice(snapshot, scoped, agent) {
    if (!snapshot) return null;
    if (!scoped) return snapshot.notice || null;
    return agent ? snapshot.notices?.[agent] || null : null;
  }
  function updateNotice() {
    selectedNotice = selectNotice(alertInfo, sessionScoped, sessionAccountAgent());
    var notice = selectedNotice;
    var ring = notice && RING[notice.level];
    S.boxShadow = ring ? (RING_BASE === "none" ? "" : RING_BASE + ", ") + ring.shadow : RING_BASE;
    describeButton();
    motion();
    renderAccounts();
  }
  async function pollAlert() {
    if (!ALERT_URL) return;
    var request = ++alertRequest;
    var snapshot = null;
    try {
      var response = await fetch(ALERT_URL, { cache: "no-store" });
      if (response.ok) snapshot = await response.json();
    } catch (_) {}
    if (request !== alertRequest) return;
    alertInfo = snapshot;
    var login = document.getElementById("agent-login");
    if (login && snapshot) login.hidden = snapshot.needs_login !== true;
    updateNotice();
  }
  if (sessionScoped) {
    window.addEventListener("stationdesk:account-context-changed", updateNotice);
  }
  var menuEl = null, modalEl = null, menuSizeObserver = null;
  function closeMenu() {
    if (menuSizeObserver) { menuSizeObserver.disconnect(); menuSizeObserver = null; }
    if (menuEl) { menuEl.remove(); menuEl = null; }
    accountsEl = null;
  }
  function positionMenu() {
    if (!menuEl) return;
    var r = btn.getBoundingClientRect(), mh = menuEl.offsetHeight, mw = menuEl.offsetWidth;
    var top = r.bottom + 8, left = r.left;
    if (top + mh > window.innerHeight - 8) top = Math.max(8, r.top - mh - 8);
    // Near the right edge the menu opens leftward, its right edge on the button's.
    if (left + mw > window.innerWidth - 8) left = Math.max(8, Math.min(r.right - mw, window.innerWidth - mw - 8));
    menuEl.style.top = top + "px";
    menuEl.style.left = left + "px";
  }
  function closeModal() { if (modalEl) { modalEl.remove(); modalEl = null; pollAlert(); } }
  // The ring's colours. A row that lit the ring wears the same colour, so the menu
  // shows where the ring's colour comes from; every other hint stays grey.
  var RING = { warn: { line: "#e6b34d", fill: "rgba(230,179,77,.12)",
                       shadow: "0 0 0 3px #e6b34d, 0 0 12px rgba(230,179,77,.65)" },
               crit: { line: "#e05a5a", fill: "rgba(224,90,90,.14)",
                       shadow: "0 0 0 3px #e05a5a, 0 0 14px rgba(224,90,90,.8)" } };
  function menuRow(label, sub, onClick, level) {
    var lit = RING[level];
    var b = document.createElement("button");
    b.type = "button";
    var rest = lit ? lit.fill : "transparent";
    b.style.cssText = "display:flex;align-items:center;gap:10px;width:100%;text-align:left;border:none;background:" + rest + ";" +
      (lit ? "box-shadow:inset 3px 0 0 " + lit.line + ";" : "") +
      "color:#e8ecf4;font:13.5px/1.35 -apple-system,system-ui,sans-serif;padding:11px 14px;cursor:pointer;";
    if (lit) {
      var dot = document.createElement("span");
      dot.style.cssText = "flex:none;width:8px;height:8px;border-radius:50%;background:" + lit.line + ";";
      b.appendChild(dot);
    }
    var body = document.createElement("div"); body.style.cssText = "flex:1;min-width:0;";
    var t = document.createElement("div"); t.textContent = label; body.appendChild(t);
    if (sub) {
      var sEl = document.createElement("div");
      sEl.textContent = sub;
      sEl.style.cssText = "margin-top:2px;font-size:11.5px;color:" + (lit ? lit.line : "#B2B6BD") + ";";
      body.appendChild(sEl);
    }
    b.appendChild(body);
    b.addEventListener("mouseenter", function () { b.style.background = lit ? lit.fill.replace(/[\d.]+\)$/, ".2)") : "rgba(255,255,255,.07)"; });
    b.addEventListener("mouseleave", function () { b.style.background = rest; });
    b.addEventListener("click", function (e) { e.preventDefault(); e.stopPropagation(); onClick(); });
    return b;
  }
  function safePanelUrl(raw) {
    try {
      var u = new URL(raw, HUB);
      return (u.protocol === "https:" || u.protocol === "http:") ? u.href : "";
    } catch (_) { return ""; }
  }
  function standalonePanelUrl(href) {
    if (!href) return "";
    var u = new URL(href);
    u.searchParams.delete("embed");
    return u.href;
  }
  function openPanel(which, title, base, width, height) {
    closeMenu();
    closeModal();
    var ov = document.createElement("div");
    ov.style.cssText = "position:fixed;inset:0;z-index:2147483100;background:rgba(0,0,0,.6);" +
      "display:flex;align-items:center;justify-content:center;" + safePad(16);
    var box = document.createElement("div");
    box.style.cssText = "background:#1b1f29;border:1px solid #3a4254;border-radius:12px;" +
      "box-shadow:0 18px 48px rgba(0,0,0,.5);width:min(" + (width || 420) + "px,100%);height:min(" + (height || 560) + "px,92vh);" +
      "box-sizing:border-box;max-height:100%;display:flex;flex-direction:column;overflow:hidden;";
    var head = document.createElement("div");
    head.style.cssText = "flex:0 0 auto;display:flex;align-items:center;gap:10px;padding:10px 12px;" +
      "border-bottom:1px solid #2c3240;color:#f2f5fa;font:600 14px -apple-system,system-ui,sans-serif;";
    var ttl = document.createElement("span"); ttl.textContent = title; ttl.style.flex = "1";
    var safeBase = safePanelUrl(base);
    var newTabHref = standalonePanelUrl(safeBase);
    var reloadHead = null, openHead = null;
    if (safeBase) {
      reloadHead = document.createElement("button");
      reloadHead.type = "button";
      reloadHead.textContent = "↻";
      reloadHead.setAttribute("aria-label", t("Retry", "다시 시도"));
      reloadHead.style.cssText = "width:34px;height:30px;border:none;border-radius:8px;background:#2b3242;color:#e8ecf4;font-size:15px;line-height:1;cursor:pointer;";
      openHead = document.createElement("a");
      openHead.href = newTabHref;
      openHead.target = "_blank";
      openHead.rel = "noopener";
      openHead.textContent = "↗";
      openHead.setAttribute("aria-label", t("Open in new tab", "새 탭에서 열기"));
      openHead.style.cssText = "display:inline-flex;align-items:center;justify-content:center;width:34px;height:30px;border-radius:8px;background:#2b3242;color:#e8ecf4;text-decoration:none;font-size:15px;line-height:1;";
    }
    var x = document.createElement("button");
    x.type = "button"; x.textContent = "✕";
    x.setAttribute("aria-label", t("Close", "닫기"));
    x.style.cssText = "width:34px;height:30px;border:none;border-radius:8px;background:#3a4254;color:#fff;" +
      "font-size:17px;line-height:1;cursor:pointer;";
    x.addEventListener("click", function (e) { e.preventDefault(); closeModal(); });
    head.appendChild(ttl);
    if (reloadHead) head.appendChild(reloadHead);
    if (openHead) head.appendChild(openHead);
    head.appendChild(x);
    var frame = document.createElement("iframe");
    var loadTimer = null;
    frame.setAttribute("allow", "clipboard-write");
    frame.style.cssText = "flex:1 1 auto;width:100%;border:none;background:#1b1f29;";
    var note = document.createElement("div");
    note.style.cssText = "display:none;padding:14px;color:#c3c9d4;font:12.5px/1.6 -apple-system,system-ui,sans-serif;";
    var noteMsg = document.createElement("div");
    var noteActions = document.createElement("div");
    noteActions.style.cssText = "display:flex;gap:8px;margin-top:12px;flex-wrap:wrap;";
    var retryBtn = document.createElement("button");
    retryBtn.type = "button";
    retryBtn.textContent = t("Retry", "다시 시도");
    retryBtn.style.cssText = "padding:6px 12px;border:none;border-radius:8px;background:#3a4254;color:#fff;font:600 12.5px -apple-system,system-ui,sans-serif;cursor:pointer;";
    noteActions.appendChild(retryBtn);
    if (newTabHref) {
      var openLink = document.createElement("a");
      openLink.href = newTabHref;
      openLink.target = "_blank";
      openLink.rel = "noopener";
      openLink.textContent = t("Open in new tab", "새 탭에서 열기");
      openLink.style.cssText = "display:inline-flex;align-items:center;padding:6px 12px;border:1px solid #465366;border-radius:8px;color:#e8ecf4;text-decoration:none;font:600 12.5px -apple-system,system-ui,sans-serif;";
      noteActions.appendChild(openLink);
    }
    note.appendChild(noteMsg);
    note.appendChild(noteActions);
    function startLoadTimer() {
      clearTimeout(loadTimer);
      loadTimer = setTimeout(function () {
        loadTimer = null;
        if (modalEl !== ov) return;
        frame.style.display = "none";
        note.style.display = "block";
        noteMsg.textContent = t("The panel did not load within 12s: ", "12초 안에 패널을 불러오지 못했습니다: ") + safeBase +
          t(" — check that its surface is installed and reachable on that address.", " — 해당 주소에 앱이 설치되어 있고 접속 가능한지 확인하세요.");
      }, 12000);
    }
    function reloadPanel() {
      if (!safeBase) return;
      note.style.display = "none";
      frame.style.display = "";
      frame.src = safeBase;
      startLoadTimer();
    }
    frame.addEventListener("load", function () {
      clearTimeout(loadTimer);
      loadTimer = null;
      frame.style.display = "";
      note.style.display = "none";
    });
    retryBtn.addEventListener("click", reloadPanel);
    if (reloadHead) reloadHead.addEventListener("click", reloadPanel);
    if (safeBase) frame.src = safeBase;
    box.appendChild(head); box.appendChild(frame); box.appendChild(note);
    ov.appendChild(box);
    ov.addEventListener("click", function (e) { if (e.target === ov) closeModal(); });
    (document.body || document.documentElement).appendChild(ov);
    modalEl = ov;
    if (safeBase) {
      startLoadTimer();
    } else {
      frame.style.display = "none";
      note.style.display = "block";
      noteActions.style.display = "none";
      noteMsg.textContent = t("Invalid panel address.", "잘못된 패널 주소입니다.");
    }
  }
  function safePad(px) {
    return "padding:max(" + px + "px, env(safe-area-inset-top, 0px)) max(" + px + "px, env(safe-area-inset-right, 0px)) " +
      "max(" + px + "px, env(safe-area-inset-bottom, 0px)) max(" + px + "px, env(safe-area-inset-left, 0px));";
  }
  function openInbox() {
    closeMenu();
    closeModal();
    var ov = document.createElement("div");
    ov.style.cssText = "position:fixed;inset:0;z-index:2147483100;background:rgba(0,0,0,.6);" +
      "display:flex;align-items:center;justify-content:center;" + safePad(8);
    var box = document.createElement("div");
    box.style.cssText = "background:#1b1f29;border:1px solid #3a4254;border-radius:12px;" +
      "box-shadow:0 18px 48px rgba(0,0,0,.5);height:88vh;width:min(clamp(360px,44vh,480px),63vh,calc(100vw - 16px));" +
      "box-sizing:border-box;max-height:100%;display:flex;flex-direction:column;overflow:hidden;";
    var head = document.createElement("div");
    head.style.cssText = "flex:0 0 auto;display:flex;align-items:center;gap:10px;padding:10px 12px;" +
      "border-bottom:1px solid #2c3240;color:#f2f5fa;font:600 14px -apple-system,system-ui,sans-serif;";
    var title = document.createElement("span"); title.textContent = t("Inbox", "받은 메시지"); title.style.flex = "1";
    var x = document.createElement("button");
    x.type = "button"; x.textContent = "✕"; x.setAttribute("aria-label", t("Close", "닫기"));
    x.style.cssText = "width:34px;height:30px;border:none;border-radius:8px;background:#3a4254;color:#fff;font-size:17px;line-height:1;cursor:pointer;";
    x.addEventListener("click", function (e) { e.preventDefault(); closeModal(); });
    head.appendChild(title); head.appendChild(x);
    var frame = document.createElement("iframe");
    frame.src = HUB + "hub/inbox.html";
    frame.title = t("Inbox", "받은 메시지");
    frame.style.cssText = "flex:1 1 auto;width:100%;border:none;background:#1b1f29;";
    box.appendChild(head); box.appendChild(frame); ov.appendChild(box);
    ov.addEventListener("click", function (e) { if (e.target === ov) closeModal(); });
    (document.body || document.documentElement).appendChild(ov);
    modalEl = ov;
  }
  // Account rows read the status this script already polls for the ring. Every action
  // opens the hub's account sheet in a panel, so sign-in and sign-out have one implementation.
  // Colours are the dark StationDesk tokens: this menu runs on pages without them.
  var accountsEl = null;
  var TONE = { "in": "#30d158", alert: "#ff6961", out: "#B2B6BD", none: "#465366" };
  function accountRow(a) {
    var row = (alertInfo.agents || []).filter(function (r) { return r.id === a[0]; })[0] || { id: a[0], status: "unknown" };
    var d = accountDescribe(row, alertInfo.known);
    var li = document.createElement("div");
    li.style.cssText = "display:flex;align-items:center;gap:12px;padding:9px 14px;min-height:54px;box-sizing:border-box;" +
      (row.status === "not_installed" ? "opacity:.55;" : "");
    var tile = document.createElement("div");
    tile.textContent = a[2];
    tile.style.cssText = "flex:none;width:34px;height:34px;border-radius:9px;background:#303E51;color:#F5F0E8;" +
      "display:flex;align-items:center;justify-content:center;font:700 13px/1 -apple-system,system-ui,sans-serif;";
    var txt = document.createElement("div");
    txt.style.cssText = "flex:1;min-width:0;";
    var name = document.createElement("div");
    name.textContent = a[1];
    name.style.cssText = "color:#F5F0E8;font:600 14px/1.35 -apple-system,system-ui,sans-serif;";
    var line = document.createElement("div");
    line.style.cssText = "display:flex;align-items:center;gap:6px;font:12.5px/1.4 -apple-system,system-ui,sans-serif;" +
      "white-space:nowrap;overflow:hidden;color:" + (d.tone === "alert" ? TONE.alert : "#B2B6BD") + ";";
    var dot = document.createElement("span");
    dot.style.cssText = "flex:none;width:7px;height:7px;border-radius:50%;background:" + TONE[d.tone] + ";";
    var lt = document.createElement("span");
    lt.textContent = d.text;
    lt.style.cssText = "overflow:hidden;text-overflow:ellipsis;";
    line.appendChild(dot); line.appendChild(lt);
    txt.appendChild(name); txt.appendChild(line);
    li.appendChild(tile); li.appendChild(txt);
    // agy cannot report its state, so it offers both.
    var ops = [];
    if (row.installed && row.status !== "logged_in") ops.push("login");
    if (row.status === "logged_in" || row.status === "unsupported") ops.push("logout");
    ops.forEach(function (op) {
      var b = document.createElement("button");
      b.type = "button";
      b.textContent = op === "logout" ? t("Log out", "로그아웃") : t("Log in", "로그인");
      b.style.cssText = "flex:none;min-height:30px;padding:0 14px;border-radius:999px;cursor:pointer;" +
        "font:600 12.5px -apple-system,system-ui,sans-serif;" +
        (op === "login" ? "border:0;background:#F5F0E8;color:#1F2937;" : "border:1px solid #465366;background:transparent;color:#F5F0E8;");
      b.addEventListener("click", function (e) {
        e.preventDefault(); e.stopPropagation();
        openPanel("accounts", op === "login" ? t("Sign in to " + a[1], a[1] + " 로그인") : t("Sign out of " + a[1], a[1] + " 로그아웃"),
          accountBase + "?agent=" + a[0] + "&do=" + op, 480, 440);
      });
      li.appendChild(b);
    });
    return li;
  }
  var MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  var WINDOWS = { "5h": ["5-hour", "5시간"], "7d": ["weekly", "주간"], rolling: ["5-hour", "5시간"],
                  weekly: ["weekly", "주간"], monthly: ["monthly", "월간"] };
  var NOTICE_NAMES = { claude: "Claude", codex: "Codex", agy: "agy (Gemini)", opencode: "OpenCode" };
  function noticeText(n) {
    var name = NOTICE_NAMES[n.agent];
    if (n.kind === "sign-in-expiry")
      return t("Claude sign-in expires in " + n.days + " days", "Claude 다시 로그인까지 " + n.days + "일");
    if (n.kind === "key-expired")
      return t("OpenCode Go key revoked or subscription ended · change the key", "OpenCode Go 키 만료·구독 끊김 · 키 교체");
    if (n.kind === "signed-out" && name)
      return t(name + " signed out · sign in again", name + " 로그아웃됨 · 다시 로그인");
    if (n.kind === "unknown" && name)
      return t("Couldn't check " + name + " sign-in", name + " 로그인 상태를 확인하지 못함");
    var windowLabel = WINDOWS[n.window];
    if (n.kind === "quota" && name && windowLabel) {
      if (n.agent === "opencode") name = "OpenCode Go";
      if (n.agent === "agy") {
        if (/^GEMINI/i.test(n.group)) name = "agy Gemini";
        else if (n.group === "CLAUDE AND GPT MODELS") name = t("agy Claude/GPT models", "agy Claude/GPT 모델");
        else name = "agy " + n.group;
      }
      var text = t(name + " " + windowLabel[0] + " usage ", name + " " + windowLabel[1] + " 사용량 ") + n.use + "%";
      var reset = n.reset && new Date(n.reset);
      if (!reset || isNaN(reset.getTime())) return text;
      var hm = String(reset.getHours()).padStart(2, "0") + ":" + String(reset.getMinutes()).padStart(2, "0");
      return text + t(" · resets " + MONTHS[reset.getMonth()] + " " + reset.getDate() + ", " + hm,
                      " · " + (reset.getMonth() + 1) + "월 " + reset.getDate() + "일 " + hm + " 리셋");
    }
    return t("An account needs attention", "계정 확인 필요");
  }
  function renderAccounts() {
    if (!accountsEl) return;
    var notice = selectedNotice;
    accountsEl.textContent = "";
    var companyPanel = alertInfo && typeof alertInfo.account_panel === "string" && alertInfo.account_panel;
    if (companyPanel || sessionScoped) {
      // One row like its neighbours; when the ring is lit, this row says why, in the ring's colour.
      var panelUrl = (companyPanel && safePanelUrl(companyPanel)) || accountBase;
      var title = companyPanel ? t("Subscription accounts", "구독 계정") : t("Agent accounts", "에이전트 계정");
      accountsEl.appendChild(menuRow(title, notice ? noticeText(notice) : "", function () {
        openPanel("accounts", title, panelUrl, 720, 640);
      }, notice && notice.level));
      return;
    }
    if (!alertInfo || !alertInfo.agents) {
      // No status to show: the account page is still one click away.
      accountsEl.appendChild(menuRow(t("Agent accounts", "에이전트 계정"), "", function () {
        openPanel("accounts", t("Agent accounts", "에이전트 계정"), accountBase);
      }));
      return;
    }
    // Four sign-in rows are a group, so only they get a heading and rules around them.
    var cap = document.createElement("div");
    cap.style.cssText = "display:flex;justify-content:space-between;padding:8px 14px 2px;" +
      "font:600 12px/1.2 -apple-system,system-ui,sans-serif;color:#B2B6BD;";
    var capName = document.createElement("span");
    capName.textContent = t("Agent accounts", "에이전트 계정");
    var sum = accountSummary(alertInfo), capSum = document.createElement("span");
    capSum.textContent = notice ? noticeText(notice) : sum.text;
    capSum.style.color = notice ? RING[notice.level].line : sum.alert ? TONE.alert : "#B2B6BD";
    capSum.style.textAlign = "right";
    cap.appendChild(capName); cap.appendChild(capSum);
    accountsEl.appendChild(separator());
    accountsEl.appendChild(cap);
    ACCOUNT_AGENTS.forEach(function (a) { accountsEl.appendChild(accountRow(a)); });
    accountsEl.appendChild(separator());
  }
  function separator() {
    var s = document.createElement("div");
    s.style.cssText = "height:1px;background:#465366;margin:5px 10px;";
    return s;
  }
  function openMenu() {
    if (menuEl) { closeMenu(); return; }
    var m = document.createElement("div");
    m.style.cssText = "position:fixed;z-index:2147483100;width:min(360px,calc(100vw - 16px));background:#263244;" +
      "border:1px solid #465366;border-radius:14px;box-shadow:0 10px 20px -5px rgba(0,0,0,.6),0 0 0 1px rgba(255,255,255,.08);" +
      "padding:5px 0;max-height:calc(100dvh - 16px);overflow-y:auto;box-sizing:border-box;";
    m.appendChild(menuRow(t("Go to StationDesk", "StationDesk 홈"), "", function () { closeMenu(); go(); }));
    m.appendChild(menuRow(t("Go back", "뒤로가기"), "", function () { closeMenu(); goBack(); }));
    m.appendChild(menuRow(t("Inbox · " + unreadCount + " unread", "받은 메시지 · 안 읽음 " + unreadCount), "", openInbox));
    accountsEl = null;
    // Rows fill in when the status poll answers; without polling the panel is the way in.
    if (accountBase && ALERT_URL) {
      accountsEl = document.createElement("div");
      m.appendChild(accountsEl);
      renderAccounts();
      pollAlert();
    } else if (accountBase) {
      m.appendChild(menuRow(t("Agent accounts", "에이전트 계정"), "", function () {
        openPanel("accounts", t("Agent accounts", "에이전트 계정"), accountBase);
      }));
    }
    if (secretBase) {
      m.appendChild(menuRow(t("Secret drop", "시크릿 전달"), document.getElementById("secret-open")
        ? t("Value stays on this box · sends only the path", "값은 박스에 보관 · 경로만 전달")
        : t("Value stays on this box · copies only the path", "값은 박스에 보관 · 경로만 복사"), function () {
        var localSecret = document.getElementById("secret-open");
        if (localSecret) { closeMenu(); localSecret.click(); }
        else openPanel("secret", t("Secret drop", "시크릿 전달"), secretBase, 420, 340);
      }));
    }
    (document.body || document.documentElement).appendChild(m);
    menuEl = m;
    positionMenu();
    // Account polling and translated text can change the open menu's size.
    menuSizeObserver = new ResizeObserver(positionMenu);
    menuSizeObserver.observe(m);
    setTimeout(function () {              // not in this same click
      document.addEventListener("pointerdown", onDocDown, true);
    }, 0);
  }
  function onDocDown(e) {
    if (menuEl && !menuEl.contains(e.target) && e.target !== btn && !btn.contains(e.target)) {
      closeMenu();
      document.removeEventListener("pointerdown", onDocDown, true);
    }
  }
  window.addEventListener("message", function (e) {
    if (stationdeskIsCloseMessage(e.data)) closeModal();
  });
  document.addEventListener("keydown", function (e) {
    if (e.key !== "Escape") return;
    if (modalEl) closeModal();
    else if (menuEl) closeMenu();
  });
  var ROOT_KEY = "stationdesk:tab-root-v1";
  var nav = window.navigation;
  var bootEntries = nav && nav.entries ? nav.entries() : null;
  if (bootEntries && bootEntries.length && history.length === bootEntries.length && bootEntries[0].key) {
    try { sessionStorage.setItem(ROOT_KEY, bootEntries[0].key); } catch (_) {}
  }
  var suppressClick = false, navigated = false;
  window.addEventListener("pageshow", function () { navigated = false; });
  function go() {
    if (navigated) return;
    navigated = true;
    window.location.href = HUB;
  }
  function goBack() {
    var cur = nav && nav.currentEntry;
    var entries = nav && nav.entries ? nav.entries() : null;
    var root = "";
    try { root = sessionStorage.getItem(ROOT_KEY) || ""; } catch (_) {}
    var atRoot = Boolean(cur && root && cur.key === root);
    if (!atRoot && (entries ? nav.canGoBack || history.length > entries.length : history.length > 1)) {
      history.back();
      return;
    }
    window.close();
    if (!window.closed && location.href !== HUB) go();
  }
  btn.addEventListener("click", function (e) {
    e.preventDefault();
    if (suppressClick) { suppressClick = false; e.stopPropagation(); return; }
    if (useMenu) { openMenu(); return; }
    go();
  });
  btn.addEventListener("keydown", function (e) {
    if (e.key === "Enter" || e.key === " ") { e.preventDefault(); if (useMenu) openMenu(); else go(); }
  });
  if (mode === "floating") {
    var start = null, dragging = false;
    var onMove = function (e) {
      if (!start) return;
      if (!dragging && Math.abs(e.clientX - start.x) + Math.abs(e.clientY - start.y) < DRAG) return;
      dragging = true;
      S.opacity = "1";
      applyXY(e.clientX - start.ox, e.clientY - start.oy);
      placed = true;
      e.preventDefault();
    };
    var onUp = function () {
      window.removeEventListener("pointermove", onMove, true);
      window.removeEventListener("pointerup", onUp, true);
      window.removeEventListener("pointercancel", onUp, true);
      S.opacity = "0.9";
      if (dragging) {
        suppressClick = true;                          // ignore the one click after this drag
        setTimeout(function () { suppressClick = false; }, 350);
        var r = btn.getBoundingClientRect();
        try { localStorage.setItem(POS_KEY, JSON.stringify({ x: r.left, y: r.top })); } catch (_) {}
      }
      start = null; dragging = false;
    };
    btn.addEventListener("pointerdown", function (e) {
      btn.setPointerCapture(e.pointerId);
      var r = btn.getBoundingClientRect();
      start = { x: e.clientX, y: e.clientY, ox: e.clientX - r.left, oy: e.clientY - r.top };
      dragging = false;
      window.addEventListener("pointermove", onMove, true);
      window.addEventListener("pointerup", onUp, true);
      window.addEventListener("pointercancel", onUp, true);
    });
  }

  function mount() {
    if (mode === "native") {
      var slot = stationdeskResolveSlot(document, targetSelector, null);
      if (!slot) {
        if (window.console && console.debug) console.debug("stationdesk-return: native target not found");
        return;
      }
      slot.appendChild(btn);
    } else {
      (document.body || document.documentElement).appendChild(btn);
    }
    if (wantBadge) {
      pollUnread();
      setInterval(pollUnread, POLL_MS);
    }
    if (ALERT_URL) {
      pollAlert();
      setInterval(pollAlert, POLL_MS);
      document.addEventListener("visibilitychange", function () {
        if (!document.hidden) pollAlert();
      });
    }
  }
  window.addEventListener("stationdesk:messages-changed", pollUnread);
  if (document.body) mount();
  else document.addEventListener("DOMContentLoaded", mount, { once: true });
})();

/* Tab-icon colour: this box's colour behind every StationDesk page's favicon, so
 * several StationDesks can be told apart in one tab strip. The owner picks a name
 * in hub settings; nginx serves it as /stationdesk-frame.json on every origin, and
 * no file means no change. Paseo re-assigns its favicon every few seconds while
 * agents run (measured 2026-11-10), so a repaint timer loses: instead the icon
 * link answers reads with the app's own URL and turns each write into the framed
 * picture. The app sees nothing changed, and its status dot lands inside the
 * frame the moment it switches. The minute check only catches a replaced link.
 */
(function () {
  "use strict";
  var COLORS = [["orange", "#EA580C", "Orange", "주황"], ["blue", "#0284C7", "Blue", "파랑"],
                ["teal", "#0D9488", "Teal", "청록"], ["purple", "#A855F7", "Purple", "보라"],
                ["green", "#16A34A", "Green", "초록"], ["red", "#DC2626", "Red", "빨강"],
                ["pink", "#EC4899", "Pink", "분홍"]];
  var SIZE = 32, INSET = 3, RADIUS = 8;
  var native = Object.getOwnPropertyDescriptor(HTMLLinkElement.prototype, "href");
  var fill = null, cache = {};   // cache: colour + icon URL -> framed picture

  function framed(src, color, done) {
    var key = color + src;
    if (cache[key]) return done(cache[key]);
    var img = new Image();
    img.onload = function () {
      var canvas = document.createElement("canvas");
      canvas.width = canvas.height = SIZE;
      var g = canvas.getContext("2d");
      g.fillStyle = color;
      g.beginPath(); g.roundRect(0, 0, SIZE, SIZE, RADIUS); g.fill();
      g.drawImage(img, INSET, INSET, SIZE - 2 * INSET, SIZE - 2 * INSET);
      try { done(cache[key] = canvas.toDataURL("image/png")); } catch (_) {}  // foreign icon: leave it
    };
    img.src = src;
  }

  function adopt(link) {
    if (link.stationdeskShow) return;
    var src = native.get.call(link);
    function show(url) {
      var want = src = new URL(url, location.href).href, color = fill;
      if (!color) return native.set.call(link, src);
      framed(src, color, function (data) {   // a slow load must not paint over a newer icon or colour
        if (src === want && fill === color) { link.type = "image/png"; native.set.call(link, data); }
      });
    }
    Object.defineProperty(link, "href", { configurable: true, get: function () { return src; }, set: show });
    link.stationdeskShow = show;
    show(src);
  }

  function check() {
    if (fill) document.querySelectorAll('link[rel~="icon"]').forEach(adopt);
  }

  function load() {
    fetch("/stationdesk-frame.json", { cache: "no-store" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .catch(function () { return null; })
      .then(function (value) {
        var hit = COLORS.filter(function (c) { return value && c[0] === value.color; })[0];
        var next = hit ? hit[1] : null;
        if (next !== fill) {
          fill = next;
          document.querySelectorAll('link[rel~="icon"]').forEach(function (link) {
            if (link.stationdeskShow) link.stationdeskShow(link.href);
          });
        }
        check();
      });
  }

  window.StationDeskFrame = { colors: COLORS, reload: load };
  if (window.top !== window.self) return;          // hidden inside iframes/previews
  load();
  setInterval(check, 60000);
  document.addEventListener("visibilitychange", function () { if (!document.hidden) load(); });
})();
