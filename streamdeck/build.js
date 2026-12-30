// Builds icons, manifest and the .streamDeckPlugin package. Needs Playwright for rendering.
const fs = require('fs'), path = require('path'), { execSync } = require('child_process');
const { chromium } = require(process.env.PLAYWRIGHT || 'playwright');
const root = path.join(__dirname, '..'), dir = path.join(__dirname, 'app.housedj.sdPlugin');
const html = fs.readFileSync(path.join(root, 'static/index.html'), 'utf8');
const sym = (n) => html.match(new RegExp(`<symbol id="i-${n}" viewBox="0 0 24 24">(.*?)</symbol>`))[1].replace(/ class="\w+"/g, '');
const I = {};
for (const n of ['play', 'pause', 'next', 'prev', 'shuffle', 'vol', 'mute']) I[n] = sym(n);
I.liked = sym('heart'); I.heart = `<g fill="none">${I.liked}</g>`;
const spk = '<path d="M2 9h4l5-4v14l-5-4H2z"/>', st = (d) => `<path fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" d="${d}"/>`;
I.volup = spk + st('M15 12h7M18.5 8.5v7'); I.voldown = spk + st('M15 12h7');
fs.writeFileSync(path.join(dir, 'bin/icons.json'), JSON.stringify(I));

const logo = fs.readFileSync(path.join(root, 'static/icon.svg'), 'utf8');
const mono = logo.replace(/<defs>.*?<\/defs>/s, '').replace(/<rect width="512"[^>]*>/, '');
const acts = [['now', 'Now Playing', 'Shows the current song. Press to play or pause.', 'play'], ['toggle', 'Play / Pause', 'Play or pause', 'play'],
  ['next', 'Next', 'Next song', 'next'], ['prev', 'Previous', 'Previous song', 'prev'], ['volup', 'Volume Up', 'Raise the volume', 'volup'],
  ['voldown', 'Volume Down', 'Lower the volume', 'voldown'], ['mute', 'Mute', 'Mute or unmute', 'mute'], ['like', 'Like', 'Like or unlike this song', 'heart'],
  ['shuffle', 'Shuffle', 'Toggle shuffle', 'shuffle'], ['volume', 'Volume Dial', 'Turn for volume, press to play or pause', 'vol']];
const g = (n, x, s) => `<g transform="translate(${x} ${x}) scale(${s / 24})" fill="#fff">${I[n].replace(/currentColor/g, '#fff')}</g>`;
const manifest = {
  $schema: 'https://schemas.elgato.com/streamdeck/plugins/manifest.json',
  UUID: 'app.housedj', Name: 'HouseDJ', Version: '1.0.3.0', Author: 'HouseDJ', Description: 'Control your HouseDJ music player.',
  Icon: 'imgs/plugin', Category: 'HouseDJ', CategoryIcon: 'imgs/category',
  CodePath: 'bin/plugin.js', SDKVersion: 2, Software: { MinimumVersion: '6.5' }, Nodejs: { Version: '20' },
  OS: [{ Platform: 'windows', MinimumVersion: '10' }, { Platform: 'mac', MinimumVersion: '12' }],
  PropertyInspectorPath: 'ui/index.html',
  Actions: acts.map(([id, Name, Tooltip]) => ({ UUID: 'app.housedj.' + id, Name, Tooltip, Icon: 'imgs/' + id, DisableAutomaticStates: true,
    Controllers: id === 'volume' ? ['Encoder'] : ['Keypad'],
    ...(id === 'volume' ? { Encoder: { layout: '$B1', TriggerDescription: { Rotate: 'Volume', Push: 'Play / Pause' } } } : {}),
    States: [{ Image: 'imgs/key-' + id, ShowTitle: false }] })),
};
fs.writeFileSync(path.join(dir, 'manifest.json'), JSON.stringify(manifest, null, 2));

(async () => {
  const b = await chromium.launch(), p = await b.newPage();
  const png = async (svg, n, file) => {
    await p.setViewportSize({ width: n, height: n });
    await p.setContent(`<style>*{margin:0}svg{width:${n}px;height:${n}px;display:block}</style>${svg}`);
    return p.screenshot({ path: file, omitBackground: true });
  };
  const both = async (svg, n, name) => { await png(svg, n, `${dir}/imgs/${name}.png`); await png(svg, n * 2, `${dir}/imgs/${name}@2x.png`); };
  await both(logo, 256, 'plugin'); await both(mono, 28, 'category');
  for (const [id, , , ic] of acts) {
    await both(`<svg viewBox="0 0 20 20">${g(ic, 1, 18)}</svg>`, 20, id);
    await both(`<svg viewBox="0 0 72 72"><rect width="72" height="72" fill="#16121f"/>${g(ic, 18, 36)}</svg>`, 72, 'key-' + id);
  }
  await png(logo, 512, path.join(root, 'desktop/icon.png'));
  const sizes = [16, 24, 32, 48, 64, 128, 256], imgs = [];
  for (const n of sizes) imgs.push(await png(logo, n));
  const head = Buffer.alloc(6 + 16 * sizes.length); head.writeUInt16LE(1, 2); head.writeUInt16LE(sizes.length, 4);
  let off = head.length;
  sizes.forEach((n, i) => { const o = 6 + 16 * i; head[o] = head[o + 1] = n % 256; head.writeUInt16LE(1, o + 4); head.writeUInt16LE(32, o + 6); head.writeUInt32LE(imgs[i].length, o + 8); head.writeUInt32LE(off, o + 12); off += imgs[i].length; });
  fs.writeFileSync(path.join(root, 'desktop/icon.ico'), Buffer.concat([head, ...imgs]));
  await b.close();
  if (!fs.existsSync(path.join(dir, 'bin/ws'))) {
    execSync('npm pack ws@8 --silent --pack-destination /tmp', { cwd: __dirname });
    fs.mkdirSync(path.join(dir, 'bin/ws'));
    execSync(`tar xzf $(ls /tmp/ws-8*.tgz | tail -1) -C ${dir}/bin/ws --strip-components=1`);
  }
  fs.mkdirSync(path.join(__dirname, 'dist'), { recursive: true });
  execSync('npx -y @elgato/cli@1 pack app.housedj.sdPlugin -o dist -f', { cwd: __dirname, stdio: 'inherit' });
})();
