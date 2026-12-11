/* Gridlock frontend — vanilla JS, no bundler.
 *
 * The backend is the source of truth: the client asks the server for legal
 * orders (moves/attacks/damage previews) and submits actions; every response
 * re-renders the board from authoritative state.
 */
"use strict";

const $ = (sel) => document.querySelector(sel);

const TERRAIN_DECOR = {
  PLAIN: "",
  FOREST: "🌲",
  MOUNTAIN: "⛰️",
  WATER: "〰️",
  HIGHLAND: "⬆️",
  OBJECTIVE: "🚩",
};

const UNIT_ICONS = { VANGUARD: "🪖", SNIPER: "🎯", TANK: "🛡️" };
const UNIT_LABELS = { VANGUARD: "Vanguard", SNIPER: "Sniper", TANK: "Heavy Tank" };

/* ------------------------------------------------------------------ */
/* Visible error reporting: nothing may fail silently ever again.      */
/* ------------------------------------------------------------------ */

function showError(msg) {
  const el = $("#error-banner");
  el.textContent = `⚠ ${msg}`;
  el.classList.remove("hidden");
}

function hideError() {
  $("#error-banner").classList.add("hidden");
}

let toastTimer = null;
function showToast(msg, ms = 2600) {
  const el = $("#toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add("hidden"), ms);
}

// Catch anything that slips through a try/catch so the user always sees it.
window.addEventListener("error", (ev) =>
  showError(`Script error: ${ev.message} (${ev.filename || "?"}:${ev.lineno || "?"})`)
);
window.addEventListener("unhandledrejection", (ev) => {
  const r = ev.reason;
  showError(`Unhandled error: ${(r && (r.stack || r.message)) || String(r)}`);
});

const state = {
  config: null,
  match: null,          // current battle match payload
  orders: null,         // orders for the selected unit
  selectedId: null,     // selected unit id
  pendingAttack: null,  // {attackerId, targetId, damage, lethal}
  unitStats: {},
  busy: false,          // an action request is in flight
  busyLabel: "",
  focus: { r: 0, c: 0 }, // keyboard focus cell on the board
  focusActive: false,   // true once the user navigates with the keyboard
  abilityMode: false,   // waiting for the player to pick an ability target
  // replay
  replay: { matchId: null, step: 0, total: 0, snapshot: null, auto: null },
};

/* ------------------------------------------------------------------ */
/* API helpers                                                         */
/* ------------------------------------------------------------------ */

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  let body = null;
  try { body = await res.json(); } catch { /* no body */ }
  if (!res.ok) {
    const detail = body && body.detail ? body.detail : `HTTP ${res.status}`;
    throw new Error(detail);
  }
  return body;
}

/* ------------------------------------------------------------------ */
/* Busy state & prominent feedback                                     */
/* ------------------------------------------------------------------ */

function setBusy(busy, label = "") {
  state.busy = busy;
  state.busyLabel = label;
  document.body.classList.toggle("is-busy", busy);
  renderBoardOverlay();
  renderHud();
}

/** Run an async action with a visible busy state; always re-renders after. */
async function withBusy(label, fn) {
  if (state.busy) return;
  setBusy(true, label);
  try {
    await fn();
  } catch (err) {
    flashError(err && err.message ? err.message : String(err));
  } finally {
    setBusy(false);
    renderBoard();
  }
}

function renderPhaseBanner() {
  const el = $("#phase-banner");
  if (!el) return;
  const m = state.match;
  let cls = "phase-banner";
  let text;
  if (!m) {
    cls += " idle";
    text = "No match in progress";
  } else if (m.winner) {
    cls += m.winner === "PLAYER" ? " win" : " lose";
    text = m.winner === "PLAYER" ? "🏆 Victory" : "💀 Defeat";
  } else if (m.draw) {
    cls += " idle";
    text = "🤝 Draw";
  } else if (state.busy) {
    cls += " busy";
    text = state.busyLabel || "Working…";
  } else if (m.phase === "PLAYER") {
    cls += " your-turn";
    text = `Turn ${m.turn} · Your move`;
  } else {
    cls += " ai-turn";
    text = `Turn ${m.turn} · AI is moving…`;
  }
  el.className = cls;
  el.textContent = text;
}

function renderBoardOverlay() {
  const el = $("#board-overlay");
  if (!el) return;
  const m = state.match;
  if (m && (m.winner || m.draw)) {
    const win = m.winner === "PLAYER";
    const draw = !!m.draw && !m.winner;
    el.className = `board-overlay show ${draw ? "draw" : win ? "win" : "lose"}`;
    el.innerHTML =
      `<div class="overlay-card">` +
      `<div class="overlay-title">${draw ? "🤝 Draw" : win ? "🏆 Victory" : "💀 Defeat"}</div>` +
      `<div class="muted">${draw ? "Both forces are spent." : win ? "The enemy force is beaten." : "Your force was beaten."}</div>` +
      `<button id="overlay-new" class="primary">Start a new match</button>` +
      `</div>`;
    const btn = $("#overlay-new");
    if (btn) btn.addEventListener("click", startMatch);
    return;
  }
  el.className = "board-overlay hidden";
  el.innerHTML = "";
}

/* ------------------------------------------------------------------ */
/* How to Play                                                        */
/* ------------------------------------------------------------------ */

const HELP_SEEN_KEY = "gridlock.helpSeen";
let helpReturnFocus = null;

function renderHelpContent() {
  if (!state.config) return;
  const holdEl = $("#help-hold-turns");
  if (holdEl) holdEl.textContent = String(state.config.hold_turns_to_win ?? 2);
  const tbody = $("#help-units");
  if (!tbody) return;
  tbody.innerHTML = Object.entries(state.config.unit_stats)
    .map(([kind, s]) => {
      const range =
        s.min_range === s.max_range ? `${s.min_range}` : `${s.min_range}–${s.max_range}`;
      return (
        `<tr><td>${UNIT_ICONS[kind] || ""} ${UNIT_LABELS[kind] || kind}</td>` +
        `<td>${s.max_hp}</td><td>${s.move}</td><td>${range}</td>` +
        `<td>${s.power}</td><td>${s.armor}</td></tr>`
      );
    })
    .join("");
  const abilities = $("#help-abilities");
  if (abilities && state.config.abilities) {
    abilities.innerHTML = Object.entries(state.config.abilities)
      .map(([kind, a]) => {
        const icon = UNIT_ICONS[kind] || "";
        const label = UNIT_LABELS[kind] || kind;
        return `<li><b>${icon} ${label}</b> — <b>${a.name}</b>: ${a.description}</li>`;
      })
      .join("");
  }
}

function openHelp() {
  const modal = $("#help-modal");
  if (!modal || !modal.classList.contains("hidden")) return;
  helpReturnFocus = document.activeElement;
  modal.classList.remove("hidden");
  const close = $("#btn-help-close");
  if (close) close.focus();
}

function closeHelp() {
  const modal = $("#help-modal");
  if (!modal || modal.classList.contains("hidden")) return;
  modal.classList.add("hidden");
  try {
    localStorage.setItem(HELP_SEEN_KEY, "1");
  } catch {
    /* storage may be blocked; the panel just reappears next time */
  }
  if (helpReturnFocus && typeof helpReturnFocus.focus === "function") {
    helpReturnFocus.focus();
  }
}

function maybeShowHelp() {
  let seen = null;
  try {
    seen = localStorage.getItem(HELP_SEEN_KEY);
  } catch {
    /* ignore */
  }
  if (!seen) openHelp();
}

/* ------------------------------------------------------------------ */
/* Board rendering                                                     */
/* ------------------------------------------------------------------ */

function hpClass(fraction) {
  if (fraction <= 0.34) return "hp-low";
  if (fraction <= 0.67) return "hp-mid";
  return "";
}

function buildCell(match, r, c) {
  const terrain = match.terrain[r][c];
  const cell = document.createElement("div");
  cell.className = `cell terrain-${terrain}`;
  cell.dataset.r = r;
  cell.dataset.c = c;
  cell.tabIndex = -1;
  cell.setAttribute("role", "gridcell");

  const decor = TERRAIN_DECOR[terrain];
  if (decor) {
    const d = document.createElement("span");
    d.className = "deco";
    d.textContent = decor;
    cell.appendChild(d);
  }

  const unit = match.units.find((u) => u.hp > 0 && u.r === r && u.c === c);
  if (unit) cell.appendChild(buildUnit(unit));

  const label = match.terrain_labels[r][c];
  const unitLabel = unit
    ? `, ${UNIT_LABELS[unit.kind]} ${unit.side === "PLAYER" ? "yours" : "enemy"} HP ${unit.hp}`
    : "";
  cell.setAttribute("aria-label", `${label} at ${r},${c}${unitLabel}`);

  cell.addEventListener("click", () => {
    state.focus = { r, c };
    onCellClick(r, c);
  });
  cell.addEventListener("mouseenter", (ev) => onCellHover(ev, r, c));
  cell.addEventListener("mousemove", (ev) => moveTooltip(ev));
  cell.addEventListener("mouseleave", hideTooltip);
  return cell;
}

function buildUnit(unit) {
  const el = document.createElement("div");
  el.className = `unit side-${unit.side}`;
  if (unit.ap === 0 && unit.side === "PLAYER") el.classList.add("exhausted");
  el.textContent = UNIT_ICONS[unit.kind] || "?";

  const frac = unit.hp / unit.max_hp;
  const bar = document.createElement("div");
  bar.className = "hpbar";
  const fill = document.createElement("div");
  fill.className = hpClass(frac);
  fill.style.width = `${Math.max(0, frac) * 100}%`;
  bar.appendChild(fill);
  el.appendChild(bar);

  if (unit.side === "PLAYER") {
    const dots = document.createElement("div");
    dots.className = "ap-dots";
    for (let i = 0; i < 2; i++) {
      const dot = document.createElement("div");
      dot.className = "ap-dot" + (i < unit.ap ? "" : " spent");
      dots.appendChild(dot);
    }
    el.appendChild(dots);
  }
  return el;
}

function renderBoard() {
  const match = state.match;
  const board = $("#board");
  board.innerHTML = "";
  board.classList.toggle("board-empty", !match);
  if (!match) {
    board.style.gridTemplateColumns = "";
    board.innerHTML =
      `<div class="empty-state">` +
      `<div class="empty-icon">⚔️</div>` +
      `<div class="empty-title">No battle in progress</div>` +
      `<div class="muted">Pick a map and difficulty, then press <b>Start Match</b>.</div>` +
      `</div>`;
    renderHud();
    renderBoardOverlay();
    return;
  }
  board.style.gridTemplateColumns = `repeat(${match.width}, auto)`;

  const moveTiles = new Set(
    (state.orders && !state.abilityMode ? state.orders.moves : []).map((m) => `${m.r},${m.c}`)
  );
  const attackTargets = new Set(
    (state.orders && !state.abilityMode ? state.orders.attacks : []).map((a) => a.target_id)
  );
  const abilityTargets = new Set(
    (state.abilityMode && state.orders && state.orders.ability
      ? state.orders.ability.targets
      : []
    ).map((t) => t.target_id)
  );

  for (let r = 0; r < match.height; r++) {
    for (let c = 0; c < match.width; c++) {
      const cell = buildCell(match, r, c);
      const key = `${r},${c}`;
      if (moveTiles.has(key)) cell.classList.add("hl-move");
      const unit = match.units.find((u) => u.hp > 0 && u.r === r && u.c === c);
      if (unit && attackTargets.has(unit.id)) cell.classList.add("hl-attack");
      if (unit && abilityTargets.has(unit.id)) cell.classList.add("hl-ability");
      if (state.selectedId && unit && unit.id === state.selectedId) {
        cell.classList.add("hl-selected");
      }
      board.appendChild(cell);
    }
  }
  syncBoardFocus();
  renderHud();
  renderBoardOverlay();
}

function cellAt(r, c) {
  return $(`#board .cell[data-r="${r}"][data-c="${c}"]`);
}

/** Roving tabindex: only the focused cell is tabbable. */
function syncBoardFocus() {
  const board = $("#board");
  if (!state.match || board.classList.contains("board-empty")) return;
  const f = state.focus;
  board.querySelectorAll(".cell").forEach((cell) => {
    const on = Number(cell.dataset.r) === f.r && Number(cell.dataset.c) === f.c;
    cell.tabIndex = on ? 0 : -1;
  });
  if (state.focusActive) {
    const el = cellAt(f.r, f.c);
    if (el) el.focus({ preventScroll: true });
  }
}

function onBoardKey(ev) {
  if (!state.match || state.busy) return;
  const maxR = state.match.height - 1;
  const maxC = state.match.width - 1;
  const f = state.focus;
  let r = Math.min(Math.max(0, f.r), maxR);
  let c = Math.min(Math.max(0, f.c), maxC);

  if (ev.key === "ArrowUp") r = Math.max(0, r - 1);
  else if (ev.key === "ArrowDown") r = Math.min(maxR, r + 1);
  else if (ev.key === "ArrowLeft") c = Math.max(0, c - 1);
  else if (ev.key === "ArrowRight") c = Math.min(maxC, c + 1);
  else if (ev.key === "Enter" || ev.key === " ") {
    ev.preventDefault();
    state.focus = { r, c };
    onCellClick(r, c);
    return;
  } else if (ev.key === "Escape") {
    clearSelection();
    renderBoard();
    return;
  } else {
    return;
  }

  ev.preventDefault();
  state.focus = { r, c };
  state.focusActive = true;
  syncBoardFocus();
}

/* ------------------------------------------------------------------ */
/* HUD                                                                 */
/* ------------------------------------------------------------------ */

function renderHud() {
  const match = state.match;
  const turnEl = $("#status-turn");
  const phaseEl = $("#status-phase");
  const holdsEl = $("#status-holds");
  const infoEl = $("#match-info");

  renderPhaseBanner();

  const newBtn = $("#btn-new");
  if (newBtn) newBtn.disabled = state.busy;

  if (!match) {
    turnEl.textContent = "—";
    phaseEl.textContent = "";
    holdsEl.textContent = "";
    infoEl.textContent = "Start a match to play.";
    $("#btn-endturn").disabled = true;
    $("#btn-undo").disabled = true;
    $("#btn-wait").disabled = true;
    return;
  }

  turnEl.textContent = `Turn ${match.turn}`;
  if (match.winner) {
    phaseEl.textContent = match.winner === "PLAYER" ? "🏆 PLAYER WINS" : "💀 AI WINS";
  } else if (match.draw) {
    phaseEl.textContent = "🤝 DRAW";
  } else {
    phaseEl.textContent = match.phase === "PLAYER" ? "Your move" : "AI thinking…";
  }
  const holdBits = [];
  if (match.player_hold > 0) holdBits.push(`You hold ${match.player_hold}/${match.hold_turns_to_win}`);
  if (match.ai_hold > 0) holdBits.push(`AI holds ${match.ai_hold}/${match.hold_turns_to_win}`);
  holdsEl.textContent = holdBits.join(" · ");

  const alive = (side) => match.units.filter((u) => u.hp > 0 && u.side === side).length;
  infoEl.innerHTML =
    `Map: <b>${match.map_name}</b> · AI: <b>${match.difficulty}</b><br>` +
    `Forces: <b>${alive("PLAYER")}</b> vs <b>${alive("AI")}</b><br>` +
    `Win by eliminating all enemies or holding an objective ` +
    `(${match.hold_turns_to_win} turns).`;

  const playerTurn = match.phase === "PLAYER" && !match.winner && !match.draw && !state.busy;
  $("#btn-endturn").disabled = !playerTurn;
  $("#btn-undo").disabled = !playerTurn || !match.can_undo;

  renderUnitCard();
  renderLog();
}

function renderUnitCard() {
  const card = $("#unit-card");
  const match = state.match;
  const abilityBtn = $("#btn-ability");
  if (!match) {
    card.textContent = "Start a match.";
    if (abilityBtn) abilityBtn.disabled = true;
    return;
  }
  const unit = match.units.find((u) => u.id === state.selectedId && u.hp > 0);
  if (!unit) {
    card.innerHTML = '<span class="muted">Select one of your units (blue).</span>';
    $("#btn-wait").disabled = true;
    if (abilityBtn) {
      abilityBtn.disabled = true;
      abilityBtn.textContent = "Ability";
    }
    return;
  }
  const s = state.unitStats[unit.kind] || {};
  const ab = state.orders && state.orders.ability;
  const playerTurn = match.phase === "PLAYER" && !match.winner && !match.draw && !state.busy;
  card.innerHTML =
    `<div class="uc-name">${UNIT_ICONS[unit.kind]} ${UNIT_LABELS[unit.kind]} ` +
    `<span class="muted">(${unit.id})</span></div>` +
    `<div class="uc-stats">` +
    `<span>HP</span><b>${unit.hp}/${unit.max_hp}</b>` +
    `<span>AP</span><b>${unit.ap}/2</b>` +
    `<span>Move</span><b>${s.move ?? "?"}</b>` +
    `<span>Range</span><b>${s.min_range ?? "?"}–${s.max_range ?? "?"}</b>` +
    `<span>Power</span><b>${s.power ?? "?"}</b>` +
    `<span>Armor</span><b>${s.armor ?? "?"}</b>` +
    `</div>` +
    (ab
      ? `<div class="uc-ability"><b>${ab.name}</b> ` +
        `<span class="muted">${ab.description}</span></div>`
      : "");
  $("#btn-wait").disabled = !playerTurn || unit.side !== "PLAYER" || unit.ap < 1;
  if (abilityBtn) {
    abilityBtn.textContent = state.abilityMode ? "Cancel ✕" : ab ? ab.name : "Ability";
    abilityBtn.title = ab ? ab.description : "";
    abilityBtn.disabled =
      !playerTurn || !ab || !ab.usable || (ab.requires_target && ab.targets.length === 0);
  }
}

function renderLog() {
  const list = $("#log-list");
  list.innerHTML = "";
  if (!state.match) return;
  for (const entry of state.match.log) {
    const li = document.createElement("li");
    li.textContent = entry.text;
    const t = entry.text;
    if (t.includes("attacks")) li.className = "log-attack";
    if (t.includes("WINS")) li.className = "log-victory";
    list.appendChild(li);
  }
  list.scrollTop = list.scrollHeight;
}

/* ------------------------------------------------------------------ */
/* Tooltip + damage preview                                            */
/* ------------------------------------------------------------------ */

function showTooltip(html, ev) {
  const tt = $("#tooltip");
  tt.innerHTML = html;
  tt.classList.remove("hidden");
  moveTooltip(ev);
}

function moveTooltip(ev) {
  const tt = $("#tooltip");
  if (tt.classList.contains("hidden")) return;
  const pad = 14;
  let x = ev.clientX + pad;
  let y = ev.clientY + pad;
  const rect = tt.getBoundingClientRect();
  if (x + rect.width > window.innerWidth - 8) x = ev.clientX - rect.width - pad;
  if (y + rect.height > window.innerHeight - 8) y = ev.clientY - rect.height - pad;
  tt.style.left = `${x}px`;
  tt.style.top = `${y}px`;
}

function hideTooltip() {
  $("#tooltip").classList.add("hidden");
}

function onCellHover(ev, r, c) {
  const match = state.match;
  if (!match) return;
  const terrain = match.terrain[r][c];
  const label = match.terrain_labels[r][c];
  const unit = match.units.find((u) => u.hp > 0 && u.r === r && u.c === c);

  let html = `<div class="tt-title">(${r},${c}) ${label}</div>`;
  if (unit) {
    const s = state.unitStats[unit.kind] || {};
    html +=
      `<div>${UNIT_ICONS[unit.kind]} ${UNIT_LABELS[unit.kind]} ` +
      `<span class="muted">(${unit.side === "PLAYER" ? "yours" : "enemy"})</span></div>` +
      `<div>HP ${unit.hp}/${unit.max_hp} · ATK ${s.power ?? "?"} · ` +
      `ARM ${s.armor ?? "?"} · RNG ${s.min_range ?? "?"}–${s.max_range ?? "?"}</div>`;

    // Damage preview when hovering a valid attack target.
    if (
      state.orders &&
      state.selectedId &&
      unit.side === "AI" &&
      state.match.phase === "PLAYER"
    ) {
      const atk = state.orders.attacks.find((a) => a.target_id === unit.id);
      if (atk) {
        const after = Math.max(0, unit.hp - atk.damage);
        html += atk.lethal
          ? `<div class="tt-lethal">⚔ ${state.selectedId} → ${unit.id}: ` +
            `${atk.damage} damage — LETHAL!</div>`
          : `<div class="tt-damage">⚔ ${state.selectedId} → ${unit.id}: ` +
            `${atk.damage} damage (HP ${unit.hp} → ${after})</div>`;
      }
    }

    // Ability preview when in ability-targeting mode.
    if (state.abilityMode && state.orders && unit.side === "AI") {
      const target = state.orders.ability.targets.find((t) => t.target_id === unit.id);
      if (target) {
        const after = Math.max(0, unit.hp - (target.damage || 0));
        html +=
          target.damage != null
            ? `<div class="tt-ability">✦ ${state.orders.ability.name}: ${target.damage} damage` +
              (target.lethal ? " — LETHAL!" : ` (HP ${unit.hp} → ${after})`) +
              `</div>`
            : `<div class="tt-ability">✦ ${state.orders.ability.name} this unit</div>`;
      }
    }
  }
  if (terrain === "OBJECTIVE") {
    html += `<div class="muted">Hold this tile for ${match.hold_turns_to_win} ` +
      `end-of-turns to win.</div>`;
  }
  showTooltip(html, ev);
}

/* ------------------------------------------------------------------ */
/* Interaction                                                         */
/* ------------------------------------------------------------------ */

function clearSelection() {
  state.selectedId = null;
  state.orders = null;
  state.abilityMode = false;
  cancelAttackConfirm();
}

/** Put the keyboard cursor on the first living player unit. */
function focusFirstPlayerUnit() {
  const m = state.match;
  if (!m) return;
  const unit = m.units.find((u) => u.side === "PLAYER" && u.hp > 0);
  if (unit) state.focus = { r: unit.r, c: unit.c };
}

function cancelAttackConfirm() {
  state.pendingAttack = null;
  $("#confirm-bar").classList.add("hidden");
}

async function onCellClick(r, c) {
  const match = state.match;
  if (!match || match.winner || match.draw || match.phase !== "PLAYER" || state.busy) return;
  const unit = match.units.find((u) => u.hp > 0 && u.r === r && u.c === c);

  // 1) clicking your own unit selects it
  if (unit && unit.side === "PLAYER") {
    cancelAttackConfirm();
    if (state.selectedId === unit.id) {
      clearSelection();
      renderBoard();
      return;
    }
    state.selectedId = unit.id;
    try {
      state.orders = await api(
        `/api/matches/${match.match_id}/orders?unit_id=${encodeURIComponent(unit.id)}`
      );
    } catch (err) {
      state.orders = null;
      flashError(err.message);
    }
    renderBoard();
    return;
  }

  // 2) ability targeting mode -> clicking a valid target uses the ability
  if (
    state.abilityMode &&
    state.orders &&
    state.orders.ability &&
    unit &&
    unit.side === "AI" &&
    state.orders.ability.targets.some((t) => t.target_id === unit.id)
  ) {
    useAbility(unit.id);
    return;
  }

  // 3) clicking a highlighted enemy target -> confirm attack
  if (
    state.orders &&
    unit &&
    unit.side === "AI" &&
    state.orders.attacks.some((a) => a.target_id === unit.id)
  ) {
    const atk = state.orders.attacks.find((a) => a.target_id === unit.id);
    state.pendingAttack = {
      attackerId: state.selectedId,
      targetId: unit.id,
      damage: atk.damage,
      lethal: atk.lethal,
    };
    $("#confirm-text").textContent =
      `Attack ${unit.id} (${UNIT_LABELS[unit.kind]}) with ${state.selectedId} ` +
      `for ${atk.damage} damage${atk.lethal ? " — LETHAL" : ""}?`;
    $("#confirm-bar").classList.remove("hidden");
    return;
  }

  // 4) clicking a blue tile -> move
  if (
    state.orders &&
    state.orders.moves.some((m) => m.r === r && m.c === c) &&
    !unit
  ) {
    cancelAttackConfirm();
    withBusy("", async () => {
      const res = await api(`/api/matches/${match.match_id}/actions`, {
        method: "POST",
        body: JSON.stringify({
          action: "move",
          unit_id: state.selectedId,
          to: { r, c },
        }),
      });
      state.match = res.match;
      hideError();
      state.orders = null; // keep selection to allow move-then-attack
      await refreshOrders();
    });
    return;
  }

  // 5) anything else clears selection
  clearSelection();
  renderBoard();
}

async function refreshOrders() {
  if (!state.selectedId || !state.match) { state.orders = null; return; }
  try {
    state.orders = await api(
      `/api/matches/${state.match.match_id}/orders?unit_id=${encodeURIComponent(state.selectedId)}`
    );
  } catch {
    state.orders = null;
  }
}

function flashError(msg) {
  showError(msg);
  const el = $("#confirm-text");
  el.textContent = `⚠ ${msg}`;
  $("#confirm-bar").classList.remove("hidden");
  setTimeout(() => {
    if (!state.pendingAttack) $("#confirm-bar").classList.add("hidden");
  }, 4000);
}

function doAttackConfirmed() {
  const p = state.pendingAttack;
  if (!p || !state.match) return;
  cancelAttackConfirm();
  withBusy("", async () => {
    const res = await api(`/api/matches/${state.match.match_id}/actions`, {
      method: "POST",
      body: JSON.stringify({
        action: "attack",
        unit_id: p.attackerId,
        target_id: p.targetId,
      }),
    });
    state.match = res.match;
    hideError();
    await refreshOrders();
  });
}

function onAbilityClick() {
  const ab = state.orders && state.orders.ability;
  if (!ab || !ab.usable || state.busy) return;
  if (!ab.requires_target) {
    useAbility(null);
    return;
  }
  state.abilityMode = !state.abilityMode;
  cancelAttackConfirm();
  renderHud();
  renderBoard();
}

function useAbility(targetId) {
  if (!state.match || !state.selectedId) return;
  const matchId = state.match.match_id;
  const unitId = state.selectedId;
  state.abilityMode = false;
  withBusy("", async () => {
    const res = await api(`/api/matches/${matchId}/actions`, {
      method: "POST",
      body: JSON.stringify({ action: "ability", unit_id: unitId, target_id: targetId }),
    });
    state.match = res.match;
    hideError();
    await refreshOrders();
  });
}

function startMatch() {
  withBusy("Starting match…", async () => {
    const res = await api("/api/matches", {
      method: "POST",
      body: JSON.stringify({
        map_name: $("#sel-map").value,
        difficulty: $("#sel-difficulty").value,
      }),
    });
    state.match = res.match;
    hideError();
    clearSelection();
    focusFirstPlayerUnit();
    showToast(
      `⚔ Match started — Turn 1 vs ${res.match.difficulty} AI on ` +
        `${res.match.map_name}. Your move, commander.`,
      4200
    );
  });
}

function endTurn() {
  if (!state.match) return;
  const matchId = state.match.match_id;
  clearSelection();
  renderBoard();
  withBusy("AI is thinking…", async () => {
    const res = await api(`/api/matches/${matchId}/end_turn`, { method: "POST" });
    state.match = res.match;
    hideError();
    await playAiTurn(res);
    if (res.match.winner) {
      showToast(res.match.winner === "PLAYER" ? "🏆 You win!" : "💀 The AI wins.", 6000);
    }
  });
}

function undoAction() {
  if (!state.match) return;
  const matchId = state.match.match_id;
  withBusy("Undoing…", async () => {
    const res = await api(`/api/matches/${matchId}/undo`, { method: "POST" });
    state.match = res.match;
    hideError();
    clearSelection();
  });
}

async function waitSelected() {
  if (!state.match || !state.selectedId) return;
  withBusy("", async () => {
    const res = await api(`/api/matches/${state.match.match_id}/actions`, {
      method: "POST",
      body: JSON.stringify({ action: "wait", unit_id: state.selectedId }),
    });
    state.match = res.match;
    hideError();
    await refreshOrders();
  });
}

/* ------------------------------------------------------------------ */
/* History & replay                                                    */
/* ------------------------------------------------------------------ */

async function loadHistory() {
  const res = await api("/api/matches");
  const tbody = $("#history-table tbody");
  tbody.innerHTML = "";
  if (res.matches.length === 0) {
    tbody.innerHTML =
      '<tr><td colspan="6" class="muted">No matches yet — fight one in the Battle tab!</td></tr>';
    return;
  }
  for (const m of res.matches) {
    const tr = document.createElement("tr");
    const statusCls = `status-${m.status}`;
    const winnerNote =
      m.status === "FINISHED"
        ? m.winner === "PLAYER" ? "Player won" : "AI won"
        : "In progress";
    tr.innerHTML =
      `<td>${m.map_name}</td><td>${m.difficulty}</td><td>${m.turn}</td>` +
      `<td class="${statusCls}">${winnerNote}</td><td>${m.updated_at}</td>` +
      `<td>` +
      (m.status === "IN_PROGRESS"
        ? `<button data-id="${m.id}" class="rp-resume primary">Resume ▸</button> `
        : "") +
      `<button data-id="${m.id}" class="rp-open">Replay ▸</button></td>`;
    tbody.appendChild(tr);
  }
  tbody.querySelectorAll(".rp-resume").forEach((btn) => {
    btn.addEventListener("click", () => resumeMatch(btn.dataset.id));
  });
  tbody.querySelectorAll(".rp-open").forEach((btn) => {
    btn.addEventListener("click", () => openReplay(btn.dataset.id));
  });
}

async function resumeMatch(matchId) {
  try {
    const res = await api(`/api/matches/${matchId}`);
    state.match = res.match;
    clearSelection();
    focusFirstPlayerUnit();
    closeReplay();
    showTab("battle");
    renderBoard();
    showToast(`Resumed match on ${res.match.map_name} (turn ${res.match.turn}).`);
  } catch (err) {
    showError(err.message);
  }
}

async function resumeLatestMatch() {
  try {
    const res = await api("/api/matches");
    const latest = (res.matches || []).find((m) => m.status === "IN_PROGRESS");
    if (!latest) return;
    const got = await api(`/api/matches/${latest.id}`);
    state.match = got.match;
    focusFirstPlayerUnit();
    renderBoard();
    showToast(
      `Resumed your match on ${got.match.map_name} (turn ${got.match.turn}).`,
      4200
    );
  } catch {
    /* Non-fatal: the battle tab is still usable with a fresh match. */
  }
}

async function openReplay(matchId) {
  state.replay.matchId = matchId;
  state.replay.step = 0;
  $("#replay-pane").classList.remove("hidden");
  $("#replay-title").textContent = `— match ${matchId.slice(0, 8)}…`;
  await renderReplayStep();
}

function closeReplay() {
  stopAuto();
  state.replay.matchId = null;
  $("#replay-pane").classList.add("hidden");
}

async function renderReplayStep() {
  const { matchId, step } = state.replay;
  if (!matchId) return;
  const res = await api(`/api/matches/${matchId}/replay?step=${step}`);
  state.replay.step = res.step;
  state.replay.total = res.total_steps;
  state.replay.snapshot = res.snapshot;
  $("#rp-step").textContent = `${res.step} / ${res.total_steps}`;
  $("#replay-event").textContent = res.event_text;
  renderReplayBoard();
}

function renderReplayBoard() {
  renderSnapshot($("#replay-board"), state.replay.snapshot);
}

/** Draw a replay/persistence snapshot into any board element. */
function renderSnapshot(board, snap) {
  board.innerHTML = "";
  if (!snap) return;
  board.style.gridTemplateColumns = `repeat(${snap.width}, auto)`;
  for (let r = 0; r < snap.height; r++) {
    for (let c = 0; c < snap.width; c++) {
      const terrain = snap.terrain[r][c];
      const cell = document.createElement("div");
      cell.className = `cell terrain-${terrain}`;
      const decor = TERRAIN_DECOR[terrain];
      if (decor) {
        const d = document.createElement("span");
        d.className = "deco";
        d.textContent = decor;
        cell.appendChild(d);
      }
      const unit = snap.units.find(
        (u) => !u.dead && u.hp > 0 && u.r === r && u.c === c
      );
      if (unit) {
        const el = document.createElement("div");
        el.className = `unit side-${unit.side}`;
        el.textContent = UNIT_ICONS[unit.kind] || "?";
        const frac = unit.hp / unit.max_hp;
        const bar = document.createElement("div");
        bar.className = "hpbar";
        const fill = document.createElement("div");
        fill.className = hpClass(frac);
        fill.style.width = `${Math.max(0, frac) * 100}%`;
        bar.appendChild(fill);
        el.appendChild(bar);
        cell.appendChild(el);
      }
      board.appendChild(cell);
    }
  }
}

function delay(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/** Step the battle board through the AI's actions, using replay snapshots. */
async function playAiTurn(res) {
  const frames = (res.ai_events || [])
    .filter((e) => ["move", "attack", "ability"].includes(e.type))
    .slice(0, 12);
  if (!frames.length) return;
  const matchId = res.match.match_id;
  for (const frame of frames) {
    let snap;
    try {
      snap = await api(`/api/matches/${matchId}/replay?step=${frame.seq + 1}`);
    } catch {
      return;
    }
    renderSnapshot($("#board"), snap.snapshot);
    state.busyLabel = snap.event_text;
    renderPhaseBanner();
    await delay(550);
  }
}

function stopAuto() {
  if (state.replay.auto) {
    clearInterval(state.replay.auto);
    state.replay.auto = null;
    $("#rp-auto").textContent = "Auto-play";
  }
}

async function toggleAuto() {
  if (state.replay.auto) { stopAuto(); return; }
  $("#rp-auto").textContent = "Stop";
  state.replay.auto = setInterval(async () => {
    if (state.replay.step >= state.replay.total) { stopAuto(); return; }
    state.replay.step += 1;
    await renderReplayStep();
  }, 800);
}

/* ------------------------------------------------------------------ */
/* Tabs & wiring                                                       */
/* ------------------------------------------------------------------ */

function showTab(name) {
  $("#tab-battle").classList.toggle("active", name === "battle");
  $("#tab-history").classList.toggle("active", name === "history");
  $("#view-battle").classList.toggle("hidden", name !== "battle");
  $("#view-history").classList.toggle("hidden", name !== "history");
  if (name === "history") loadHistory();
  else stopAuto();
}

async function init() {
  state.config = await api("/api/config");
  state.unitStats = state.config.unit_stats;
  const buildEl = $("#status-build");
  if (buildEl && state.config.version) buildEl.textContent = `build ${state.config.version}`;

  const mapSel = $("#sel-map");
  for (const m of state.config.maps) {
    const opt = document.createElement("option");
    opt.value = m.name;
    opt.textContent = m.label;
    mapSel.appendChild(opt);
  }
  renderHelpContent();

  $("#btn-new").addEventListener("click", startMatch);
  $("#btn-endturn").addEventListener("click", endTurn);
  $("#btn-undo").addEventListener("click", undoAction);
  $("#btn-wait").addEventListener("click", waitSelected);
  $("#btn-ability").addEventListener("click", onAbilityClick);
  $("#btn-confirm-attack").addEventListener("click", doAttackConfirmed);
  $("#btn-cancel-attack").addEventListener("click", () => {
    cancelAttackConfirm();
    renderBoard();
  });
  $("#board").addEventListener("keydown", onBoardKey);

  $("#btn-help").addEventListener("click", openHelp);
  $("#btn-help-close").addEventListener("click", closeHelp);
  $("#btn-help-start").addEventListener("click", closeHelp);
  $("#help-modal").addEventListener("click", (ev) => {
    if (ev.target === $("#help-modal")) closeHelp();
  });
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") closeHelp();
  });

  $("#tab-battle").addEventListener("click", () => showTab("battle"));
  $("#tab-history").addEventListener("click", () => showTab("history"));

  $("#rp-first").addEventListener("click", async () => {
    state.replay.step = 0; await renderReplayStep();
  });
  $("#rp-back").addEventListener("click", async () => {
    state.replay.step = Math.max(0, state.replay.step - 1); await renderReplayStep();
  });
  $("#rp-fwd").addEventListener("click", async () => {
    state.replay.step = Math.min(state.replay.total, state.replay.step + 1);
    await renderReplayStep();
  });
  $("#rp-last").addEventListener("click", async () => {
    state.replay.step = state.replay.total; await renderReplayStep();
  });
  $("#rp-auto").addEventListener("click", toggleAuto);
  $("#rp-exit").addEventListener("click", closeReplay);

  renderBoard();
  await resumeLatestMatch();
  maybeShowHelp();
  registerServiceWorker();
}

/** Register the PWA service worker (needs HTTPS or localhost). */
function registerServiceWorker() {
  if (!("serviceWorker" in navigator)) return;
  const secure =
    location.protocol === "https:" ||
    location.hostname === "localhost" ||
    location.hostname === "127.0.0.1";
  if (!secure) return;
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js").catch(() => {
      /* offline shell is a bonus, never block the game on it */
    });
  });
}

init().catch((err) => {
  showError(
    `Failed to initialize: ${err.message}. ` +
      `Is the server running at ${window.location.origin}? ` +
      `Try a hard refresh (Ctrl+Shift+R).`
  );
  document.body.insertAdjacentHTML(
    "beforeend",
    `<p style="color:#ff5d5d;padding:16px">Failed to load game config: ${err.message}</p>`
  );
});
