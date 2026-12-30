const { app, BrowserWindow, Menu, Tray, ipcMain, shell, nativeImage, net } = require('electron');
const fs = require('fs');
const path = require('path');

const cfgFile = () => path.join(app.getPath('userData'), 'config.json');
let cfg = {}, win = null, tray = null, quitting = false;
const save = () => { fs.mkdirSync(path.dirname(cfgFile()), { recursive: true }); fs.writeFileSync(cfgFile(), JSON.stringify(cfg)); };
const server = () => process.env.HOUSEDJ_SERVER || cfg.server || '';
const originOf = (u) => { try { return new URL(u).origin; } catch { return ''; } };
const external = (u) => { if (/^https?:\/\//.test(u)) shell.openExternal(u); };
const icon = () => nativeImage.createFromPath(path.join(__dirname, 'icon.png'));

app.commandLine.appendSwitch('autoplay-policy', 'no-user-gesture-required');
app.setAppUserModelId('app.housedj.desktop');

function show() { if (!win) return; if (win.isMinimized()) win.restore(); win.show(); win.focus(); }
function command(cmd, value = 0) {
  if (win && originOf(win.webContents.getURL()) === server())
    win.webContents.executeJavaScript(`typeof onLive === 'function' && onLive(${JSON.stringify({ type: 'cmd', cmd, value })})`, true).catch(() => {});
}
const controls = () => [
  { label: 'Play / Pause', click: () => command('toggle') },
  { label: 'Next', click: () => command('next') },
  { label: 'Previous', click: () => command('prev') },
];
function load() { if (server()) win.loadURL(server()).catch(() => {}); else setup(); }
function setup(error = '') { win.loadFile(path.join(__dirname, 'setup.html'), { query: { server: server(), error } }); }

function create() {
  const b = cfg.bounds || { width: 1280, height: 820 };
  win = new BrowserWindow({ ...b, minWidth: 420, minHeight: 500, backgroundColor: '#000000', title: 'HouseDJ', icon: icon(),
    autoHideMenuBar: true, show: false,
    webPreferences: { preload: path.join(__dirname, 'preload.js'), backgroundThrottling: false, contextIsolation: true, sandbox: true } });
  if (cfg.max) win.maximize();
  win.once('ready-to-show', () => win.show());
  const wc = win.webContents;
  wc.setWindowOpenHandler(({ url }) => { external(url); return { action: 'deny' }; });
  wc.on('will-navigate', (e, url) => { if (originOf(url) !== server()) { e.preventDefault(); external(url); } });
  wc.on('did-fail-load', (e, code, desc, url, main) => { if (main && code !== -3) setup(`Can't reach ${server()}.`); });
  wc.session.setPermissionRequestHandler((w, perm, cb) => cb(['fullscreen', 'media', 'clipboard-sanitized-write'].includes(perm)));
  win.on('app-command', (e, c) => { if (c === 'browser-backward') wc.navigationHistory.goBack(); if (c === 'browser-forward') wc.navigationHistory.goForward(); });
  win.on('close', (e) => {
    cfg.bounds = win.getNormalBounds(); cfg.max = win.isMaximized(); save();
    if (!quitting && cfg.tray !== false) {
      e.preventDefault(); win.hide();
      if (!cfg.told && process.platform === 'win32') { cfg.told = true; save(); tray.displayBalloon({ title: 'HouseDJ is still running', content: 'Open it again or quit from the tray icon.' }); }
    }
  });
  win.on('session-end', () => { quitting = true; });
  load();

  tray = new Tray(icon().resize({ width: 32 }));
  tray.setToolTip('HouseDJ');
  tray.on('click', show);
  tray.setContextMenu(Menu.buildFromTemplate([{ label: 'Open HouseDJ', click: show }, { type: 'separator' }, ...controls(),
    { type: 'separator' }, { label: 'Quit', click: () => app.quit() }]));
  Menu.setApplicationMenu(Menu.buildFromTemplate([
    { label: 'HouseDJ', submenu: [
      { label: 'Change server…', click: () => setup() },
      { label: 'Keep running in tray when closed', type: 'checkbox', checked: cfg.tray !== false, click: (i) => { cfg.tray = i.checked; save(); } },
      { label: 'Start with Windows', type: 'checkbox', checked: app.getLoginItemSettings().openAtLogin, click: (i) => app.setLoginItemSettings({ openAtLogin: i.checked }) },
      { type: 'separator' }, { label: 'Quit', accelerator: 'Ctrl+Q', click: () => app.quit() }] },
    { label: 'Edit', submenu: [{ role: 'cut' }, { role: 'copy' }, { role: 'paste' }, { role: 'selectAll' }] },
    { label: 'View', submenu: [{ role: 'reload' }, { role: 'resetZoom' }, { role: 'zoomIn' }, { role: 'zoomOut' }, { role: 'togglefullscreen' }] },
    { label: 'Playback', submenu: [...controls(),
      { label: 'Volume up', accelerator: 'Ctrl+Up', click: () => command('volume', 5) },
      { label: 'Volume down', accelerator: 'Ctrl+Down', click: () => command('volume', -5) }] },
  ]));
}

ipcMain.on('open', (e, url) => external(String(url)));
ipcMain.on('focus', () => show());
ipcMain.handle('server', async (e, raw) => {
  if (!e.senderFrame.url.startsWith('file:')) return 'Not allowed';
  let u = String(raw).trim(); if (!/^https?:\/\//.test(u)) u = 'http://' + u;
  const o = originOf(u); if (!o || o === 'null') return 'Enter an address like 192.168.1.10:8088';
  try { const r = await net.fetch(o + '/api/ping', { signal: AbortSignal.timeout(5000) }); if (!(await r.json()).ok) throw 0; }
  catch { return `No HouseDJ server found at ${o}.`; }
  cfg.server = o; save(); load(); return '';
});

if (!app.requestSingleInstanceLock()) app.quit();
else {
  app.on('second-instance', show);
  app.on('before-quit', () => { quitting = true; });
  app.whenReady().then(() => { try { cfg = JSON.parse(fs.readFileSync(cfgFile(), 'utf8')); } catch {} create(); });
}
