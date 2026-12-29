// Drives the real page in a real browser: node tests/live_page_check.mjs [folder for pictures]
import { spawn } from "node:child_process"; import http from "node:http"; import fs from "node:fs"; import os from "node:os"; import path from "node:path"; import readline from "node:readline";
const root = path.resolve(import.meta.dirname, ".."), pics = process.argv[2], tmp = fs.mkdtempSync(path.join(os.tmpdir(), "ultron-page-"));
const nap = ms => new Promise(r => setTimeout(r, ms)); let bad = 0;
const check = (name, ok, extra = "") => { if (!ok) bad++; console.log(ok ? "ok  " : "FAIL", name, ok ? "" : JSON.stringify(extra)); };
const host = spawn(path.join(root, ".venv/Scripts/python.exe"), ["tests/page_host.py", "--real"], { cwd: root, stdio: ["pipe", "pipe", "inherit"] });
const lines = readline.createInterface({ input: host.stdout })[Symbol.asyncIterator](), next = async () => JSON.parse((await lines.next()).value);
const tell = async t => { host.stdin.write(t + "\n"); return next(); }, link = await next(), base = link.split("/#")[0];
const edge = spawn("C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe", ["--headless=new", "--disable-gpu", "--no-first-run", "--remote-debugging-port=0", "--user-data-dir=" + tmp, "--window-size=1200,860", "about:blank"], { stdio: "ignore" });
let port; for (let i = 0; i < 100 && !port; i++) { await nap(100); try { port = fs.readFileSync(path.join(tmp, "DevToolsActivePort"), "utf8").split("\n")[0]; } catch {} }
async function tab(url) {
  const t = await (await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, { method: "PUT" })).json(), ws = new WebSocket(t.webSocketDebuggerUrl); await new Promise(r => ws.onopen = r);
  let n = 0; const wait = new Map(); ws.onmessage = e => { const m = JSON.parse(e.data); if (m.id) { wait.get(m.id)(m); wait.delete(m.id); } };
  const cdp = (method, params = {}) => new Promise(r => { wait.set(++n, r); ws.send(JSON.stringify({ id: n, method, params })); });
  const js = async x => { const r = (await cdp("Runtime.evaluate", { expression: x, awaitPromise: true, returnByValue: true, userGesture: false })).result; return r.exceptionDetails ? "ERR " + r.exceptionDetails.exception?.description : r.result.value; };
  await cdp("Page.enable"); await cdp("Page.navigate", { url }); await nap(700);
  const at = async id => js(`(()=>{const r=$("${id}").getBoundingClientRect();return [r.x+r.width/2,r.y+r.height/2]})()`);
  const click = async (id, count = 1) => { const [x, y] = await at(id); for (let c = 1; c <= count; c++) for (const type of ["mousePressed", "mouseReleased"]) await cdp("Input.dispatchMouseEvent", { type, x, y, button: "left", clickCount: c, pointerType: "mouse" }); await nap(250); };
  const key = async (k, text = k.length === 1 ? k : "") => { const code = { Enter: 13, " ": 32, Tab: 9 }[k] || (/[a-z0-9]/i.test(k) ? k.toUpperCase().charCodeAt(0) : 0); if (k === "Enter") text = "\r"; await cdp("Input.dispatchKeyEvent", { type: text ? "keyDown" : "rawKeyDown", key: k, text, windowsVirtualKeyCode: code, code: k === "Enter" ? "Enter" : k === " " ? "Space" : k }); await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: k, windowsVirtualKeyCode: code }); };
  const type = async s => { for (const c of s) await key(c); };
  const pic = async name => { if (pics) fs.writeFileSync(path.join(pics, name + ".png"), Buffer.from((await cdp("Page.captureScreenshot")).result.data, "base64")); };
  return { cdp, js, click, key, type, pic, at };
}
try {
  const p = await tab(link), st = () => p.js("state"), ask = async t => { await p.js(`text.focus(),text.value=""`); await p.type(t); await p.key("Enter"); await nap(400); };
  check("opens and is ready", await st() === "idle", await st());
  check("secret gone from the address", await p.js("location.href") === base + "/", await p.js("location.href"));
  check("REAL MODE label", await p.js("$('mode').textContent") === "REAL MODE"); await p.pic("idle");

  await ask("run whoami");
  check("waiting, exact command shown", await st() === "confirm" && await p.js("$('exact').textContent") === "whoami", await st());
  check("not clickable at first", await p.js("ok.disabled") === true); await p.click("ok"); await nap(900);
  check("then clickable, focus elsewhere", await p.js("!ok.disabled && document.activeElement!==ok")); await p.pic("confirm");
  await p.key("Enter"); await p.key(" "); await p.key("Enter"); await nap(200);
  check("Enter and Space do nothing", (await tell("x")).did.length === 0 && await st() === "confirm", await st());
  let hit = false; for (let i = 0; i < 12; i++) { await p.key("Tab", ""); hit ||= await p.js("document.activeElement===ok"); } check("Tab never reaches Confirm", !hit);
  await p.js("ok.click(); for (const t of ['pointerdown','mousedown','click']) ok.dispatchEvent(new PointerEvent(t,{bubbles:true,pointerType:'mouse',button:0,detail:1}))"); await nap(200);
  check("scripted clicks do nothing", (await tell("x")).did.length === 0);
  const [x, y] = await p.at("ok"); await p.cdp("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ x, y }] }); await p.cdp("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] }); await nap(300);
  check("a touch does nothing", (await tell("x")).did.length === 0);
  await tell("heard Confirm."); await p.click("mic"); check("listening", await st() === "listening", await st()); await p.pic("listening"); await p.click("mic"); await nap(400);
  check("spoken confirm does nothing", (await tell("x")).did.length === 0, await tell("x"));
  await ask("run whoami"); await nap(900); await p.click("ok", 2);
  let d = await tell("x"); check("a mouse click approves exactly once", d.did.join() === "whoami", d);
  check("focus not on Confirm afterwards", await p.js("document.activeElement!==ok"));

  await ask("run hostname"); await nap(900); await p.js("text.focus()"); await p.cdp("Input.insertText", { text: "confirm" }); await p.key("Enter"); await nap(300);
  check("pasted or dictated confirm refused", (await tell("x")).did.length === 1); await p.js("text.focus()"); await p.type("confirm"); await p.key("Enter"); await nap(400);
  check("typed confirm approves", (await tell("x")).did.join() === "whoami,hostname", await tell("x"));
  await ask("delete junk.txt"); await nap(300); check("exact file path shown", (await p.js("$('exact').textContent")).endsWith("Desktop\\junk.txt")); await p.click("no"); check("Cancel", await st() === "idle" && (await tell("x")).did.length === 2);
  await ask("run echo <img src=x onerror=window.hacked=1>"); check("text can't become page code", !await p.js("window.hacked||document.querySelector('#app img')") && (await p.js("$('exact').textContent")).includes("<img")); 
  await nap(7000); check("times out by itself", await st() === "idle" && (await tell("x")).did.length === 2, await st());
  await ask("shut down"); await nap(900); await p.click("ok"); check("shutdown countdown with Cancel only", await p.js("!$('ask').hidden && ok.hidden && +$('count').textContent>25"), await p.js("$('count').textContent")); await p.pic("shutdown"); await p.click("no"); check("shutdown stopped", await p.js("$('ask').hidden") && (await tell("x")).did.length === 2);

  await tell("think 2"); await tell("speech 2.5"); await ask("why is the sky blue"); check("thinking", await st() === "thinking", await st()); await p.pic("thinking"); await nap(2100); check("speaking", await st() === "speaking", await st()); await nap(300); await p.pic("speaking");
  await p.click("mic"); check("Stop speaking works", await st() === "idle", await st());
  await p.click("mute"); check("mute voice", await p.js("$('mute').textContent") === "Unmute voice"); await p.click("mute");
  await tell("think 0"); await tell("speech 0.05"); await tell("error Windows is blocking the microphone for desktop apps."); await p.click("mic"); await nap(200); check("problem state", await st() === "error", await st()); await p.pic("error"); await tell("error");

  await p.js("window.n=0; {const f=ctx.clearRect.bind(ctx); ctx.clearRect=(...a)=>{n++;f(...a)}}"); await tell("heard Hello."); await p.click("mic"); await nap(1000); const live = await p.js("n");
  await p.js("Object.defineProperty(document,'hidden',{configurable:true,get:()=>true}); document.dispatchEvent(new Event('visibilitychange'))"); await nap(200); const a = await p.js("n"); await nap(1000); const b = await p.js("n");
  check(`animates when visible (${live} frames in ~1 s), stops when hidden (${b - a})`, live > 10 && b === a); await p.js("delete document.hidden; document.dispatchEvent(new Event('visibilitychange'))"); await nap(500); check("resumes", await p.js("n") > b); await p.click("mic"); await nap(300);

  // Another website, open in the same browser, tries everything it can
  const evil = http.createServer((q, r) => { r.setHeader("Content-Type", "text/html"); r.end("<body>evil"); }).listen(0, "127.0.0.1"); await nap(50);
  for (const h of ["127.0.0.1", "localhost"]) { const e = await tab(`http://${h}:${evil.address().port}/`), before = await tell("x");
    const out = await e.js(`(async()=>{const B=${JSON.stringify(base)},o=[];for(const u of ["/api/type","/api/approve","/api/talk","/events","/"])for(const mode of ["cors","no-cors"])for(const ct of ["application/json","text/plain"]){try{const r=await fetch(B+u,{method:u[1]=="a"?"POST":"GET",mode,headers:{"Content-Type":ct},...(u[1]=="a"?{body:'{"text":"volume"}'}:{})});o.push([u,mode,r.type,r.type=="opaque"?"":await r.text()])}catch{}}
     const f=document.createElement("iframe");f.src=B;document.body.append(f);await new Promise(r=>setTimeout(r,500));let seen="";try{seen=f.contentDocument?.body?.innerText||""}catch{}return {read:o.filter(x=>x[2]!="opaque"),seen}})()`);
    const after = await tell("x"); check(`website on ${h} can read nothing and do nothing`, out.read?.length === 0 && !out.seen && after.lines === before.lines, [out, before, after]); }
  evil.close();
  await p.cdp("Page.reload"); await nap(800); check("reload keeps working", await st() === "idle", await st());
  await p.cdp("Emulation.setDeviceMetricsOverride", { width: 420, height: 860, deviceScaleFactor: 1, mobile: false }); await ask("run whoami"); await nap(900); check("no sideways scrolling when narrow", await p.js("document.documentElement.scrollWidth<=innerWidth")); check("transcript height is capped", await p.js("$('log').clientHeight<=innerHeight*.37")); await p.js("scrollTo(0,0)"); await p.pic("narrow"); await p.cdp("Emulation.setDeviceMetricsOverride", { width: 1200, height: 800, deviceScaleFactor: 1, mobile: false });
  const until = async x => { for (let i = 0; i < 40 && !(await p.js(x)); i++) await nap(100); };
  await until("innerWidth>1000"); await nap(300);
  await p.click("wake"); await until("snap.wake && snap.mic"); check("wake switch on, MIC ON sign and tab title", await p.js("$('wake').getAttribute('aria-checked')==='true' && $('mic-sign').textContent.startsWith('MIC ON') && document.title.includes('MIC ON')"), await p.js("$('mic-sign').textContent")); await p.pic("wake");
  await p.click("wake"); await until("!snap.mic"); check("wake switch off, sign says Mic off", await p.js("$('mic-sign').textContent==='Mic off' && !document.title.includes('MIC')"));
  await p.click("switch"); await until("snap.practice"); check("back to practice at once", await p.js("$('mode').textContent") === "PRACTICE MODE"); await p.click("switch"); await nap(1100);
  check("real mode only asks, with a warning", await p.js("$('mode').textContent==='PRACTICE MODE' && $('exact').textContent.startsWith('Warning')")); await p.pic("realmode"); await p.key("Enter"); await p.key(" "); await nap(200); check("keys don't approve real mode", await p.js("snap.practice")); await nap(1000); await until("waiting && !ok.disabled"); await nap(300);   // the keys pressed the focused switch, which asks again
  await p.click("ok"); for (let i = 0; i < 30 && await p.js("snap.practice"); i++) await nap(100); check("a click switches to real mode", await p.js("$('mode').textContent") === "REAL MODE" && await p.js("app.classList.contains('real')")); await p.pic("real");
  await p.click("quit"); await nap(900); check("says so when Friday closes", await st() === "closed", await st());
} catch (e) { bad++; console.log("FAIL crashed", e); }
finally { host.kill(); edge.kill(); await nap(800); try { fs.rmSync(tmp, { recursive: true, force: true, maxRetries: 5 }); } catch {} }
console.log(bad ? `${bad} FAILED` : "ALL PAGE CHECKS PASSED"); process.exit(bad ? 1 : 0);
