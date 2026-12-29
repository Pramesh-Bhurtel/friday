"use strict";
const $ = id => document.getElementById(id);
const app = $("app"), text = $("text"), ok = $("ok"), ctx = $("lamp").getContext("2d");
const WORDS = {
  idle: ["Ready", "Press Talk, or type a request."],
  listening: ["Listening", "Speak now. I stop when you do."],
  thinking: ["Thinking", "Working out what you need."],
  speaking: ["Speaking", "Press Stop to silence me."],
  confirm: ["Approve?", "Nothing happens unless you say so."],
  error: ["Problem", ""],
  closed: ["Closed", "Friday isn't running, or this page is out of date. Type page in Friday's window to open a new one."],
};
let token = null, snap = { state: "closed" }, state = "closed", waiting = null;
let since = 0, deadline = null, powerEnds = null, armed = null, level = 0;

// ---------- talking to Friday ----------
async function post(name, body = {}) {
  try {
    const r = await fetch("/api/" + name, { method: "POST", body: JSON.stringify(body),
      headers: { "Content-Type": "application/json", "X-Friday-Token": token || "" } });
    return r;
  } catch { return null; }
}
async function start() {
  const key = location.hash.slice(1);
  if (key) {
    history.replaceState(null, "", "/");              // used once, then gone
    const r = await post("open", { key });
    if (r && r.ok) token = (await r.json()).token;
  } else token = sessionStorage.getItem("token");     // this tab was reloaded
  if (!token) return show({ state: "closed" });
  sessionStorage.setItem("token", token);
  for (let misses = 0; misses < 5; misses++) {
    if (await follow()) misses = 0;
    show({ state: "closed" });
    await new Promise(done => setTimeout(done, 1500));
  }
}
async function follow() {
  let got = false;
  try {
    const r = await fetch("/events", { headers: { "X-Friday-Token": token } });
    if (!r.ok) return false;
    $("log").replaceChildren();
    const reader = r.body.pipeThrough(new TextDecoderStream()).getReader();
    for (let rest = ""; ;) {
      const { done, value } = await reader.read();
      if (done) return got;
      const lines = (rest + value).split("\n");
      rest = lines.pop();
      for (const line of lines) {
        const m = JSON.parse(line);
        if ("level" in m) level = m.level;
        if (m.state) { got = true; show(m); }
      }
    }
  } catch { return got; }
}

// ---------- showing it ----------
function show(m) {
  const now = performance.now();
  if (m.state !== state) since = now;
  snap = m; state = m.state;
  app.dataset.state = state;
  $("state").textContent = WORDS[state][0];
  $("detail").textContent = m.detail || WORDS[state][1];
  document.title = (m.mic ? "● MIC ON " : "") + WORDS[state][0] + " - Friday";
  const live = state !== "closed";
  $("mode").hidden = !live;
  $("mode").textContent = m.practice ? "PRACTICE MODE" : "REAL MODE";
  $("mode").className = m.practice ? "" : "real";
  app.classList.toggle("real", live && !m.practice);
  $("switch").textContent = m.practice ? "Switch to real mode" : "Back to practice mode";
  $("switch").hidden = !live;
  $("mic-sign").hidden = !live;
  $("mic-sign").className = m.mic ? "on" : "";
  $("mic-sign").textContent = !m.mic ? "Mic off" : state === "listening" ? "MIC ON: recording" : "MIC ON: waiting for “Friday”";
  $("wake").setAttribute("aria-checked", !!m.wake);
  $("wake").textContent = m.wake ? "Wake word: on" : "Wake word: off";
  for (const id of ["mic", "mute", "text", "wake", "switch", "quit"]) $(id).disabled = !live;
  $("mic").disabled = !live || state === "thinking";
  $("mic").textContent = state === "listening" ? "Done talking" : m.speaking ? "Stop speaking" : "Talk";
  $("mute").textContent = m.muted ? "Unmute voice" : "Mute voice";

  const w = m.waiting || null, isNew = w && (!waiting || waiting.id !== w.id);
  waiting = w; armed = null;
  powerEnds = m.power ? now + m.power.left * 1000 : null;
  deadline = w ? (w.left == null ? null : now + w.left * 1000) : powerEnds;
  $("ask").hidden = !w && !m.power;
  ok.hidden = !w;
  if (w) {
    $("title").textContent = w.title;
    $("exact").textContent = w.exact;
    ok.textContent = w.button;
    $("how").textContent = "Click with the mouse, or type confirm below. Speech can't approve.";
    if (isNew) {                       // time to look before it can be clicked
      text.value = ""; typedByHand = true;
      ok.disabled = true;
      setTimeout(() => { if (waiting && waiting.id === w.id) ok.disabled = false; }, 900);
    }
  } else if (m.power) {
    $("title").textContent = m.power.restart ? "This PC is about to restart" : "This PC is about to shut down";
    $("exact").textContent = "Save your work, or press Cancel to stop it.";
    $("how").textContent = "";
  }
  for (const line of m.log || []) {
    const li = document.createElement("li"), who = document.createElement("b"), said = document.createElement("span");
    who.textContent = line.who === "you" ? "You" : "Friday";
    said.textContent = line.text;      // always plain text, never HTML
    li.append(who, said);
    $("log").append(li);
  }
  while ($("log").children.length > 100) $("log").firstChild.remove();
  if ((m.log || []).length || isNew) $("log").scrollTop = $("log").scrollHeight;
  tick(); wake();
}
function tick() {
  if ($("ask").hidden) return;
  $("count").textContent = deadline === null ? snap.limit : Math.max(0, Math.ceil((deadline - performance.now()) / 1000));
  $("unit").textContent = deadline === null ? "seconds, once I finish speaking" : "seconds left";
}
setInterval(tick, 250);

// ---------- approving: a real mouse click, or typed on the keyboard ----------
ok.addEventListener("mousedown", e => e.preventDefault());        // never takes focus
ok.addEventListener("pointerdown", e => {
  armed = e.isTrusted && e.pointerType === "mouse" && e.button === 0 && waiting ? waiting.id : null;
});
ok.addEventListener("click", e => {
  const id = armed; armed = null;
  if (!e.isTrusted || e.detail < 1 || !id || !waiting || waiting.id !== id) return;
  ok.disabled = true;
  post("approve", { id }).then(r => {
    if ((!r || !r.ok) && waiting && waiting.id === id) ok.disabled = false;   // busy: may try again
  });
});
let typedByHand = true, lastKey = "";
text.addEventListener("keydown", e => { lastKey = e.isTrusted ? e.key : ""; });
text.addEventListener("input", e => {
  if (!text.value) typedByHand = true;                            // starting over
  else if (!(e.inputType || "").startsWith("delete") && !(e.inputType === "insertText" && e.data === lastKey)) typedByHand = false;
  lastKey = "";
});
$("form").addEventListener("submit", async e => {
  e.preventDefault();
  const value = text.value.trim();
  if (!value) return;
  if (value.toLowerCase() === "confirm" && !typedByHand) {
    text.value = ""; typedByHand = true;
    $("how").textContent = "That was pasted or dictated. Please type confirm on the keyboard.";
    return;
  }
  const r = await post("type", { text: value, id: waiting ? waiting.id : null });
  if (r && r.ok) { text.value = ""; typedByHand = true; }
  else if (r && r.status === 409) $("detail").textContent = "One moment, I'm still busy. Try again shortly.";
});
$("no").addEventListener("click", () => post("cancel"));
$("mic").addEventListener("click", () => post(state === "listening" ? "done" : snap.speaking ? "hush" : "talk"));
$("wake").addEventListener("click", () => post("wake", { on: !snap.wake }));
$("switch").addEventListener("click", () => post("mode", { practice: !snap.practice }));
$("quit").addEventListener("click", () => post("quit"));
$("mute").addEventListener("click", () => post("mute", { on: !snap.muted }));

// ---------- the lamp: each state moves differently, not just its colour ----------
const TURN = Math.PI * 2, RINGS = 10, still = matchMedia("(prefers-reduced-motion: reduce)");
const FPS = { idle: 8, listening: 30, thinking: 24, speaking: 24, confirm: 4, error: 0, closed: 0 };
let frame = 0, drawn = 0, soft = 0;
const history_ = new Array(RINGS + 1).fill(0);
function draw(now) {
  const c = ctx.canvas, box = c.getBoundingClientRect(), d = Math.min(devicePixelRatio || 1, 2);
  const W = Math.round(box.width * d), H = Math.round(box.height * d);
  if (!W || !H) return;
  if (c.width !== W || c.height !== H) { c.width = W; c.height = H; }
  ctx.setTransform(d, 0, 0, d, 0, 0);
  ctx.clearRect(0, 0, box.width, box.height);
  const R = Math.min(box.width, box.height) * .47, x = box.width / 2, y = box.height / 2;
  const t = still.matches ? 0 : now / 1000, thick = R / RINGS * .55;
  ctx.strokeStyle = ctx.fillStyle = getComputedStyle(app).getPropertyValue("--lamp");
  if (state === "listening") {         // your voice enters at the rim and travels inward
    soft += ((level || 0) - soft) * .4;
    history_.unshift(soft); history_.length = RINGS + 1;
  } else { soft = 0; history_.fill(0); }
  const left = !waiting ? 1 : deadline === null ? 1 : Math.max(0, (deadline - performance.now()) / 1000 / snap.limit);
  for (let k = 1; k <= RINGS; k++) {
    const f = k / RINGS, r = R * (.14 + .84 * f);
    let light = .2, parts = 1, gap = 0, turn = 0, dx = 0;
    if (state === "idle") light = .2 + .12 * Math.sin(t * .8 - f * 1.5);                         // slow breathing
    if (state === "listening") light = .16 + .84 * Math.min(1, history_[RINGS - k] * 1.6);       // inward, follows your voice
    if (state === "thinking") { parts = 3; gap = .35; turn = t * (k % 2 ? .9 : -.6) + k; light = .75; }  // broken, turning
    if (state === "speaking") light = .15 + .85 * Math.max(0, Math.sin(f * 7 - t * 5)) ** 2;     // waves going outward
    if (state === "confirm") light = f <= left + .001 ? .95 : .14;                                // rings go out with the time
    if (state === "error" || state === "closed") { parts = 2; gap = .28; turn = -.6; light = k % 2 ? .8 : .12; dx = k % 2 ? 0 : 6; } // split, still
    ctx.globalAlpha = Math.max(.1, Math.min(1, light));
    ctx.lineWidth = state === "confirm" ? thick * 1.35 : thick;
    for (let p = 0; p < parts; p++) {
      const a = turn + p * TURN / parts;
      ctx.beginPath(); ctx.arc(x + dx, y, r, a + gap / 2, a + TURN / parts - gap / 2 + (parts === 1 ? .001 : 0)); ctx.stroke();
    }
  }
  ctx.globalAlpha = 1;
  if (state !== "error" && state !== "closed") { ctx.beginPath(); ctx.arc(x, y, R * .08, 0, TURN); ctx.fill(); }
}
function loop(now) {
  frame = 0;
  const fps = still.matches ? (state === "confirm" ? 1 : 0) : FPS[state];
  if (now - drawn >= 1000 / (fps || 1) - 4) { drawn = now; draw(now); }
  if (fps && !document.hidden) frame = fps > 20 ? requestAnimationFrame(loop) : setTimeout(() => { frame = requestAnimationFrame(loop); }, 1000 / fps);
}
function wake() {
  if (document.hidden) return;
  drawn = 0;
  if (!frame) frame = requestAnimationFrame(loop);
}
document.addEventListener("visibilitychange", wake);
addEventListener("resize", wake);
start();
