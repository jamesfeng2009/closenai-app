#!/usr/bin/env node
// Capture phone-only references from the frozen HTML prototype using Chrome CDP.
// No npm browser dependency or network access is required.
import crypto from 'node:crypto';
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const frontend = path.resolve(here, '..');
const repo = path.resolve(frontend, '..');
const defaultSource = path.join(repo, 'closenai-prd/ui-prototype/closenai-v2-ui-prototype.html');
const args = process.argv.slice(2);
let outputDir = '';
let source = defaultSource;
let chrome = process.env.CHROME_BIN || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const nodes = [];
for (let i = 0; i < args.length; i += 1) {
  if (args[i] === '--output-dir') outputDir = args[++i];
  else if (args[i] === '--source') source = args[++i];
  else if (args[i] === '--chrome') chrome = args[++i];
  else if (args[i] === '--node') nodes.push(args[++i]);
  else throw new Error(`Unknown argument: ${args[i]}`);
}
if (!outputDir) throw new Error('Usage: ios_prototype_reference.mjs --output-dir <dir> [--node onboarding --node demo]');
const selectedNodes = nodes.length ? nodes : ['onboarding', 'demo'];
if (!fs.existsSync(source)) throw new Error(`Prototype not found: ${source}`);
if (!fs.existsSync(chrome)) throw new Error(`Chrome not found: ${chrome}; set CHROME_BIN or --chrome`);
fs.mkdirSync(outputDir, { recursive: true });

const getJSON = (url) => new Promise((resolve, reject) => {
  http.get(url, (response) => {
    let body = '';
    response.on('data', (chunk) => { body += chunk; });
    response.on('end', () => {
      try { resolve(JSON.parse(body)); } catch (error) { reject(error); }
    });
  }).on('error', reject);
});
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'closenai-prototype-chrome-'));
let browser;
let ws;

try {
  browser = spawn(chrome, [
    '--headless=new', '--remote-debugging-port=0', `--user-data-dir=${profile}`,
    '--no-first-run', '--no-default-browser-check', '--disable-background-networking',
    '--hide-scrollbars', '--force-device-scale-factor=3', '--window-size=390,844',
    pathToFileURL(source),
  ], { stdio: 'ignore' });

  const portFile = path.join(profile, 'DevToolsActivePort');
  let port;
  for (let i = 0; i < 100; i += 1) {
    if (fs.existsSync(portFile)) {
      port = Number(fs.readFileSync(portFile, 'utf8').split('\n')[0]);
      if (port) break;
    }
    await sleep(100);
  }
  if (!port) throw new Error('Chrome DevTools port was not created');
  const version = await getJSON(`http://127.0.0.1:${port}/json/version`);
  const pages = await getJSON(`http://127.0.0.1:${port}/json/list`);
  const page = pages.find((item) => item.type === 'page' && item.url.endsWith(path.basename(source)));
  if (!page) throw new Error('Prototype page target not found');

  ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });
  let nextId = 0;
  const pending = new Map();
  ws.onmessage = (event) => {
    const message = JSON.parse(event.data);
    if (!message.id || !pending.has(message.id)) return;
    const { resolve, reject } = pending.get(message.id);
    pending.delete(message.id);
    if (message.error) reject(new Error(JSON.stringify(message.error)));
    else resolve(message.result);
  };
  const cdp = (method, params = {}) => new Promise((resolve, reject) => {
    const id = ++nextId;
    pending.set(id, { resolve, reject });
    ws.send(JSON.stringify({ id, method, params }));
  });

  await cdp('Page.enable');
  await cdp('Runtime.enable');
  await cdp('Emulation.setDeviceMetricsOverride', {
    width: 390, height: 844, deviceScaleFactor: 3, mobile: false,
  });
  await cdp('Runtime.evaluate', {
    expression: `(() => {
      const style = document.createElement('style');
      style.id = 'ui-test-reference-layout';
      style.textContent = 'body{padding:0!important;margin:0!important;display:block!important;min-height:0!important;overflow:hidden!important}.rail{display:none!important}.phone{transform:none!important;margin:0!important;border-radius:0!important;border:0!important;box-shadow:none!important}.notch{display:none!important}';
      document.head.appendChild(style);
    })()`,
  });
  await sleep(400);

  const sourceBytes = fs.readFileSync(source);
  const metadata = {
    source,
    sha256: crypto.createHash('sha256').update(sourceBytes).digest('hex'),
    bytes: sourceBytes.length,
    chrome: version.Browser,
    viewportPoints: [390, 844],
    deviceScaleFactor: 3,
    capture: 'viewport clip 0,0,390,844 at CDP scale 1; expected PNG 1170x2532',
    referenceLayout: {
      unchanged: ['frozen HTML', 'business screen content', 'prototype status bar', 'typography and cards'],
      hidden: ['#rail', '.notch'],
      normalized: ['body padding/margin', '.phone transform/border/radius/shadow'],
      reason: 'Isolate the phone from the documentation page without editing the source file.',
    },
    note: 'Web reference, not an iOS screenshot. Prototype/iOS status icons differ and require explicit exemptions. The expanded design-spec disclosure is documentation chrome; record it separately from app UI.',
    capturedAtUTC: new Date().toISOString(),
  };

  for (const node of selectedNodes) {
    await cdp('Runtime.evaluate', { expression: `showScreen(${JSON.stringify(node)})` });
    await sleep(650);
    const expression = `(() => {
      const phone = document.querySelector('.phone');
      const screen = document.getElementById('screen-${node}');
      if (!screen) throw new Error('Missing screen-${node}');
      const rect = (element) => {
        const r = element.getBoundingClientRect();
        return { x: r.x, y: r.y, width: r.width, height: r.height };
      };
      const style = (element) => {
        const s = getComputedStyle(element);
        return { fontFamily: s.fontFamily, fontSize: s.fontSize, fontWeight: s.fontWeight,
          lineHeight: s.lineHeight, color: s.color, backgroundColor: s.backgroundColor,
          padding: s.padding, borderRadius: s.borderRadius };
      };
      const selected = [...screen.querySelectorAll('.hero,.sub,.btn,.card,.head .t,.pill')]
        .slice(0, 12).map((element, index) => ({
          index, tag: element.tagName, className: element.className,
          text: (element.textContent || '').trim().replace(/\\s+/g, ' ').slice(0, 160),
          frame: rect(element), style: style(element),
        }));
      return { phone: rect(phone), screen: rect(screen), screenStyle: style(screen),
        scrollTop: screen.scrollTop, selected };
    })()`;
    const evaluated = await cdp('Runtime.evaluate', { expression, returnByValue: true });
    if (evaluated.exceptionDetails) throw new Error(JSON.stringify(evaluated.exceptionDetails));
    const geometry = evaluated.result.value;
    const r = geometry.phone;
    if (r.x !== 0 || r.y !== 0 || r.width !== 390 || r.height !== 844) {
      throw new Error(`Unexpected .phone rect for ${node}: ${JSON.stringify(r)}`);
    }
    fs.writeFileSync(path.join(outputDir, `${node}-geometry.json`), `${JSON.stringify(geometry, null, 2)}\n`);
    const screenshot = await cdp('Page.captureScreenshot', {
      format: 'png', captureBeyondViewport: false,
      clip: { x: 0, y: 0, width: 390, height: 844, scale: 1 },
    });
    const bytes = Buffer.from(screenshot.data, 'base64');
    if (bytes.toString('ascii', 1, 4) !== 'PNG') throw new Error('Expected PNG output');
    const width = bytes.readUInt32BE(16);
    const height = bytes.readUInt32BE(20);
    if (width !== 1170 || height !== 2532) {
      throw new Error(`Unexpected PNG dimensions for ${node}: ${width}x${height}`);
    }
    fs.writeFileSync(path.join(outputDir, `${node}.png`), bytes);
    console.log(`${node}: ${width}x${height}`);
  }
  fs.writeFileSync(path.join(outputDir, 'metadata.json'), `${JSON.stringify(metadata, null, 2)}\n`);
} finally {
  if (ws) ws.close();
  if (browser && browser.exitCode === null && browser.signalCode === null) {
    await new Promise((resolve) => {
      const timer = setTimeout(resolve, 3000);
      browser.once('exit', () => { clearTimeout(timer); resolve(); });
      browser.kill('SIGTERM');
    });
  }
  try {
    fs.rmSync(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 100 });
  } catch (error) {
    console.warn(`Chrome profile cleanup skipped: ${error.message}`);
  }
}

function pathToFileURL(file) {
  return `file://${path.resolve(file).split(path.sep).map(encodeURIComponent).join('/')}`;
}
