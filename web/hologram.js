"use strict";
/* Hologram Protocol demo — in-browser simulation.
   Real systematic Reed-Solomon over GF(256), polynomial 0x11d, generator 2,
   matching CONTRACT.md semantics: any k of n shards rebuild the original.
   The first k shards are the (zero-padded) data chunks verbatim. */

/* ---------- GF(256) arithmetic: tables generated, not hard-coded ---------- */
const GF_POLY = 0x11d;
const GF_EXP = new Uint8Array(512);
const GF_LOG = new Uint8Array(256);
(function buildGfTables() {
  let x = 1;
  for (let i = 0; i < 255; i++) {
    GF_EXP[i] = x;
    GF_LOG[x] = i;
    x <<= 1;                       // multiply by generator 2
    if (x & 0x100) x ^= GF_POLY;   // reduce modulo 0x11d
  }
  for (let i = 255; i < 512; i++) GF_EXP[i] = GF_EXP[i - 255];
})();

function gfMul(a, b) {
  if (a === 0 || b === 0) return 0;
  return GF_EXP[GF_LOG[a] + GF_LOG[b]];
}
function gfDiv(a, b) {
  if (b === 0) throw new Error("GF division by zero");
  if (a === 0) return 0;
  return GF_EXP[(GF_LOG[a] - GF_LOG[b] + 255) % 255];
}
function gfInv(a) {
  if (a === 0) throw new Error("GF inverse of zero");
  return GF_EXP[255 - GF_LOG[a]];
}
function gfPow(a, p) {
  if (p === 0) return 1;
  if (a === 0) return 0;
  return GF_EXP[(GF_LOG[a] * p) % 255];
}

/* ---------- Matrix helpers over GF(256) ---------- */
function gfMatrixInvert(matrix) {
  const size = matrix.length;
  const aug = matrix.map((row, i) => {
    const r = row.slice();
    for (let j = 0; j < size; j++) r.push(i === j ? 1 : 0);
    return r;
  });
  for (let col = 0; col < size; col++) {
    let pivot = -1;
    for (let r = col; r < size; r++) if (aug[r][col] !== 0) { pivot = r; break; }
    if (pivot === -1) throw new Error("Singular matrix over GF(256)");
    [aug[col], aug[pivot]] = [aug[pivot], aug[col]];
    const invPivot = gfInv(aug[col][col]);
    for (let j = 0; j < 2 * size; j++) aug[col][j] = gfMul(aug[col][j], invPivot);
    for (let r = 0; r < size; r++) {
      if (r === col || aug[r][col] === 0) continue;
      const factor = aug[r][col];
      for (let j = 0; j < 2 * size; j++) aug[r][j] ^= gfMul(factor, aug[col][j]);
    }
  }
  return aug.map((row) => row.slice(size));
}
function gfMatrixMultiply(a, b) {
  return a.map((row) =>
    b[0].map((_, j) => row.reduce((acc, v, t) => acc ^ gfMul(v, b[t][j]), 0)));
}

/* Encoding matrix: Vandermonde (distinct evaluation points) made systematic
   by multiplying by the inverse of its top k x k block, so the top block
   becomes the identity and any k rows stay linearly independent. */
function encodingMatrix(k, n) {
  const vandermonde = [];
  for (let r = 0; r < n; r++) {
    const x = r; // distinct points 0..n-1 (n <= 16 here, well under 256)
    const row = [];
    for (let c = 0; c < k; c++) row.push(c === 0 ? 1 : gfPow(x, c));
    vandermonde.push(row);
  }
  const topInv = gfMatrixInvert(vandermonde.slice(0, k));
  return gfMatrixMultiply(vandermonde, topInv);
}

/* ---------- Reed-Solomon encode / any-k decode ---------- */
function shardLen(dataLen, k) { return Math.max(1, Math.ceil(dataLen / k)); }

function rsEncode(data, k, n) {
  if (!(1 <= k && k <= n && n <= 255)) throw new Error("Need 1 <= k <= n <= 255");
  const len = shardLen(data.length, k);
  const chunks = [];
  for (let i = 0; i < k; i++) {
    const chunk = new Uint8Array(len);
    chunk.set(data.subarray(i * len, Math.min((i + 1) * len, data.length)));
    chunks.push(chunk);
  }
  const matrix = encodingMatrix(k, n);
  return matrix.map((row) => {
    const shard = new Uint8Array(len);
    for (let pos = 0; pos < len; pos++) {
      let acc = 0;
      for (let c = 0; c < k; c++) acc ^= gfMul(row[c], chunks[c][pos]);
      shard[pos] = acc;
    }
    return shard;
  });
}

function rsDecode(shardsByIndex, k, n, origLen) {
  const indices = Object.keys(shardsByIndex).map(Number).sort((a, b) => a - b);
  if (indices.length < k) {
    throw new Error("Cannot rebuild: " + indices.length + " of " + k + " needed shards survive.");
  }
  const chosen = indices.slice(0, k);
  const len = shardsByIndex[chosen[0]].length;
  for (const i of chosen) {
    if (shardsByIndex[i].length !== len) throw new Error("Inconsistent shard lengths");
  }
  const matrix = encodingMatrix(k, n);
  const inverse = gfMatrixInvert(chosen.map((i) => matrix[i]));
  const out = new Uint8Array(k * len);
  for (let c = 0; c < k; c++) {
    for (let pos = 0; pos < len; pos++) {
      let acc = 0;
      for (let r = 0; r < k; r++) acc ^= gfMul(inverse[c][r], shardsByIndex[chosen[r]][pos]);
      out[c * len + pos] = acc;
    }
  }
  return out.subarray(0, origLen);
}

/* ---------- Demo UI ---------- */
const PRESETS = [
  "The harbour lights came on one by one, and the ferry crossed the dark water carrying everyone's letters home.",
  "Cut a hologram in half and each half still shows the whole picture, only dimmer. Erasure coding does the same for data: any k of n coded fragments rebuild the original page.",
  "Order #42: 3 crates, 17.5 kg, shelf B-9. Symbols: <tag> & \"quotes\" — ünïcode ✓ survives the shatter too."
];

const $ = (id) => document.getElementById(id);
const state = { k: 4, n: 7, shards: [], lost: new Set(), origBytes: null, origHash: null };

function hexPreview(bytes, max) {
  const shown = Array.from(bytes.subarray(0, max), (b) => b.toString(16).padStart(2, "0")).join(" ");
  return bytes.length > max ? shown + " …" : shown;
}

async function sha256Hex(bytes) {
  if (window.crypto && crypto.subtle) {
    const digest = await crypto.subtle.digest("SHA-256", bytes);
    return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
  }
  // Fallback checksum (labelled honestly in the UI as unavailable SHA-256 is rare;
  // FNV-1a keeps verification working on non-secure contexts).
  let h = 0x811c9dc5;
  for (const b of bytes) { h ^= b; h = Math.imul(h, 0x01000193) >>> 0; }
  return "fnv1a-" + h.toString(16).padStart(8, "0");
}

function survivingCount() { return state.shards.length - state.lost.size; }

function updateCounters() {
  const { k, n } = state;
  $("k-value").textContent = k;
  $("n-value").textContent = n;
  $("counter-overhead").textContent =
    (n / k).toFixed(2) + "× the original size (" + n + " shards for " + k + " data chunks)";
  const copies = n - k + 1;
  $("counter-replication").textContent =
    copies + " full copies = " + copies.toFixed(2) + "× the original size";
  $("counter-losable").textContent = (n - k) + " of " + n + " shards";
}

function updateRebuildAvailability() {
  const have = state.shards.length ? survivingCount() : 0;
  const btn = $("rebuild-btn");
  if (!state.shards.length) {
    btn.disabled = true;
    $("shard-status").textContent = "No shards yet — shatter the page first.";
    $("rebuild-status").textContent = "Nothing to rebuild yet.";
    return;
  }
  $("shard-status").textContent =
    have + " of " + state.n + " shards survive; " + state.k + " are needed to rebuild." +
    (state.lost.size ? " Lost: shard " + Array.from(state.lost).sort((a, b) => a - b).join(", ") + "." : " None lost yet.");
  if (have >= state.k) {
    btn.disabled = false;
    $("rebuild-status").textContent =
      "Ready: " + have + " surviving shards, " + state.k + " needed. Rebuild is possible.";
  } else {
    btn.disabled = true;
    $("rebuild-status").textContent =
      "Cannot rebuild: only " + have + " of the " + state.k +
      " needed shards survive. Restore at least " + (state.k - have) + " shard(s) to continue.";
  }
}

function renderShards() {
  const grid = $("shard-grid");
  grid.innerHTML = "";
  state.shards.forEach((shard, index) => {
    const lost = state.lost.has(index);
    const kind = index < state.k ? "data shard" : "parity shard";
    const card = document.createElement("button");
    card.type = "button";
    card.className = "shard-card" + (lost ? " lost" : "");
    card.id = "shard-" + index;
    card.setAttribute("aria-pressed", lost ? "true" : "false");
    card.setAttribute("aria-label",
      "Shard " + index + ", " + kind + ", " + shard.length + " bytes, currently " +
      (lost ? "lost" : "surviving") + ". Activate to " + (lost ? "restore" : "lose") + " it.");
    card.innerHTML =
      "<span class='shard-title'>Shard " + index + " · " + kind + "</span>" +
      "<span class='shard-state'>" + (lost ? "LOST" : "SURVIVING") + "</span>" +
      "<span class='shard-hex'>" + hexPreview(shard, 12) + "</span>" +
      "<span class='shard-size'>" + shard.length + " bytes</span>";
    card.addEventListener("click", () => {
      if (state.lost.has(index)) state.lost.delete(index); else state.lost.add(index);
      renderShards();
      updateRebuildAvailability();
      const again = $("shard-" + index);
      if (again) again.focus();
    });
    grid.appendChild(card);
  });
}

async function shatter() {
  const text = $("input-text").value;
  const bytes = new TextEncoder().encode(text);
  if (bytes.length === 0) {
    $("shard-status").textContent = "The page is empty — write something first, then shatter it.";
    return;
  }
  state.origBytes = bytes;
  state.shards = rsEncode(bytes, state.k, state.n);
  state.lost = new Set();
  state.origHash = await sha256Hex(bytes);
  $("hash-original").textContent = state.origHash.slice(0, 16);
  $("hash-rebuilt").textContent = "—";
  $("hash-status").textContent = "Not rebuilt yet";
  $("output-text").value = "";
  renderShards();
  updateRebuildAvailability();
}

async function rebuild() {
  const surviving = {};
  state.shards.forEach((shard, index) => {
    if (!state.lost.has(index)) surviving[index] = shard;
  });
  let rebuilt;
  try {
    rebuilt = rsDecode(surviving, state.k, state.n, state.origBytes.length);
  } catch (err) {
    $("rebuild-status").textContent = "Cannot rebuild: " + err.message;
    $("hash-status").textContent = "Not rebuilt — not enough shards";
    return;
  }
  const text = new TextDecoder().decode(rebuilt);
  $("output-text").value = text;
  const hash = await sha256Hex(rebuilt);
  $("hash-rebuilt").textContent = hash.slice(0, 16);
  const match = hash === state.origHash;
  $("hash-status").textContent = match
    ? "Verified: rebuilt checksum matches the original."
    : "MISMATCH: rebuilt checksum differs from the original — corruption detected.";
  $("rebuild-status").textContent = match
    ? "Rebuilt successfully from " + survivingCount() + " surviving shards (any " + state.k + " would do)."
    : "Rebuilt bytes failed checksum verification.";
}

function syncSliders(changed) {
  let k = Number($("k-slider").value);
  let n = Number($("n-slider").value);
  if (n < k) {
    if (changed === "k") { n = k; $("n-slider").value = n; }
    else { k = n; $("k-slider").value = k; }
  }
  state.k = k; state.n = n;
  updateCounters();
}

function init() {
  $("input-text").value = PRESETS[0];
  const updateBytes = () => {
    $("input-bytes").textContent = new TextEncoder().encode($("input-text").value).length;
  };
  updateBytes();
  $("input-text").addEventListener("input", updateBytes);
  $("preset").addEventListener("change", () => {
    $("input-text").value = PRESETS[Number($("preset").value)];
    updateBytes();
  });
  $("k-slider").addEventListener("input", () => syncSliders("k"));
  $("n-slider").addEventListener("input", () => syncSliders("n"));
  $("shatter-btn").addEventListener("click", shatter);
  $("rebuild-btn").addEventListener("click", rebuild);
  syncSliders("k");
  updateRebuildAvailability();
  $("loading").hidden = true;
  $("app").hidden = false;
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", init);
} else {
  init();
}
