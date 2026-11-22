const fs = require("node:fs");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const { spawn } = require("node:child_process");
const { setTimeout: sleep } = require("node:timers/promises");

const root = path.resolve("D:/MiniCode/CortexTerm");
const output = path.join(root, "artifacts", "memory-v2-doc-preview");
const documentPath = path.join(root, "docs", "memory-v2-design.html");
fs.mkdirSync(output, { recursive: true });
const profile = fs.mkdtempSync(path.join(output, "chrome-profile-"));
const child = spawn(
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
  ["--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
   "--remote-debugging-port=0", `--user-data-dir=${profile}`, "about:blank"],
  { windowsHide: true, stdio: "ignore" }
);
let socket;
let browserSocket;
let serial = 0;
const pending = new Map();
const errors = [];
function connect(url) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(url);
    ws.addEventListener("open", () => resolve(ws), { once: true });
    ws.addEventListener("error", reject, { once: true });
  });
}
function call(method, params = {}) {
  const id = ++serial;
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => { pending.delete(id); reject(new Error(`CDP timeout: ${method}`)); }, 12000);
    pending.set(id, { resolve, reject, timer });
    socket.send(JSON.stringify({ id, method, params }));
  });
}
async function evaluate(expression) {
  const result = await call("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
  if (result.exceptionDetails) throw new Error(JSON.stringify(result.exceptionDetails));
  return result.result.value;
}
async function capture(name, clip) {
  const result = await call("Page.captureScreenshot", { format: "png", captureBeyondViewport: !!clip, ...(clip ? { clip } : {}) });
  fs.writeFileSync(path.join(output, `${name}.png`), Buffer.from(result.data, "base64"));
}
async function main() {
  const endpoint = path.join(profile, "DevToolsActivePort");
  for (let attempt = 0; attempt < 60 && !fs.existsSync(endpoint); attempt++) await sleep(150);
  if (!fs.existsSync(endpoint)) throw new Error("Chrome did not expose DevTools");
  const [port, browserPath] = fs.readFileSync(endpoint, "utf8").trim().split(/\r?\n/);
  const targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
  socket = await connect(targets.find(t => t.type === "page").webSocketDebuggerUrl);
  socket.addEventListener("message", ({ data }) => {
    const msg = JSON.parse(String(data));
    if (msg.method === "Runtime.exceptionThrown") errors.push(msg.params.exceptionDetails);
    const item = pending.get(msg.id);
    if (!item) return;
    clearTimeout(item.timer);
    pending.delete(msg.id);
    msg.error ? item.reject(new Error(JSON.stringify(msg.error))) : item.resolve(msg.result);
  });
  await call("Page.enable");
  await call("Runtime.enable");
  await call("Emulation.setDeviceMetricsOverride", { width: 1440, height: 1100, deviceScaleFactor: 1, mobile: false });
  await call("Page.navigate", { url: pathToFileURL(documentPath).href });
  for (let attempt = 0; attempt < 30; attempt++) {
    if (await evaluate("document.readyState === 'complete' && !!document.querySelector('#sources')")) break;
    await sleep(100);
  }
  await evaluate("document.fonts.ready.then(() => true)");
  const report = await evaluate(`(() => {
    const ids = [...document.querySelectorAll('[id]')].map(e => e.id);
    return {
      title: document.title,
      sections: document.querySelectorAll('main section').length,
      diagrams: document.querySelectorAll('figure.diagram svg').length,
      duplicateIds: ids.filter((v,i) => ids.indexOf(v) !== i),
      brokenAnchors: [...document.querySelectorAll('a[href^="#"]')].filter(a => !document.getElementById(a.hash.slice(1))).map(a => a.hash),
      externalAssets: [...document.querySelectorAll('script[src],link[href],img[src]')].map(e => e.src || e.href),
      links: [...document.querySelectorAll('a[href]')].filter(a => !a.getAttribute('href').startsWith('#')).map(a => a.getAttribute('href')),
      viewportWidth: innerWidth, scrollWidth: document.documentElement.scrollWidth,
      textCharacters: document.querySelector('main').innerText.length
    };
  })()`);
  report.brokenLocalLinks = report.links.filter(link => !fs.existsSync(path.resolve(path.dirname(documentPath), decodeURIComponent(link))));
  await capture("desktop-top");
  for (const [id, name] of [["overview","01-overview"],["extraction","02-sequence"],["search","03-search"],["storage","04-transaction"],["lifecycle","05-states"]]) {
    const clip = await evaluate(`(() => { const r = document.querySelector('#${id} .diagram').getBoundingClientRect(); return {x:r.x+scrollX,y:r.y+scrollY,width:r.width,height:r.height,scale:1}; })()`);
    await capture(name, clip);
  }
  report.modeButtons = [];
  for (const mode of ["legacy", "raw", "hybrid", "recall"]) {
    const result = await evaluate(`(() => {
      document.querySelector('[data-mode="${mode}"]').click();
      return {mode:"${mode}", pressed:document.querySelectorAll('[aria-pressed="true"]').length,
              text:document.querySelector('#mode-detail').innerText};
    })()`);
    report.modeButtons.push(result);
  }
  await evaluate("document.querySelector('[data-mode=\"raw\"]').click()");
  await call("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 1, mobile: false });
  await evaluate("scrollTo(0,0)");
  report.mobile = await evaluate("({viewportWidth:innerWidth,scrollWidth:document.documentElement.scrollWidth})");
  report.mobileOverflowElements = await evaluate(`(() => [...document.querySelectorAll('main *')].filter(e => {
    let p=e.parentElement;
    while(p && p!==document.body) {if (['auto','scroll','hidden'].includes(getComputedStyle(p).overflowX)) return false; p=p.parentElement;}
    const r=e.getBoundingClientRect();return r.right>document.documentElement.clientWidth+1;
  }).map(e=>({tag:e.tagName,class:e.className,text:e.textContent.slice(0,90),right:e.getBoundingClientRect().right})).slice(0,20))()`);
  await capture("mobile-top");
  await call("Emulation.setEmulatedMedia", { media: "print" });
  report.print = await evaluate("({sidebar:getComputedStyle(document.querySelector('aside')).display, sections:document.querySelectorAll('main section').length})");
  report.javascriptErrors = errors;
  fs.writeFileSync(path.join(output, "verification.json"), JSON.stringify(report, null, 2), "utf8");
  if (report.duplicateIds.length || report.brokenAnchors.length || report.brokenLocalLinks.length || errors.length ||
      report.scrollWidth > report.viewportWidth || report.mobile.scrollWidth > report.mobile.viewportWidth ||
      report.modeButtons.some(item => item.pressed !== 1) || report.diagrams !== 5) {
    throw new Error("Document verification failed; see verification.json");
  }
  console.log(JSON.stringify({ sections: report.sections, diagrams: report.diagrams, textCharacters: report.textCharacters,
    desktopOverflow: false, mobileOverflow: false, brokenLinks: 0, scriptErrors: errors.length, output }));
  browserSocket = await connect(`ws://127.0.0.1:${port}${browserPath}`);
  browserSocket.send(JSON.stringify({ id: 1, method: "Browser.close" }));
  await sleep(600);
}
main().catch(error => { console.error(error.message); process.exitCode = 1; }).finally(async () => {
  if (socket) socket.close();
  if (browserSocket) browserSocket.close();
  if (child.exitCode === null) child.kill();
  await sleep(600);
  // Delete only the profile directory created above, after verifying its resolved parent.
  const resolved = path.resolve(profile);
  if (path.dirname(resolved) !== path.resolve(output) || !path.basename(resolved).startsWith("chrome-profile-")) {
    throw new Error("Unsafe preview-profile cleanup target");
  }
  try { fs.rmSync(resolved, { recursive: true, force: true, maxRetries: 3, retryDelay: 200 }); }
  catch (error) { console.error("Preview profile retained:", error.code); }
});
