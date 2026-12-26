// Run with node --test tests/browser.cjs and playwright-core on Node's module path.
const { test, before, after } = require('node:test');
const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
const { mkdtempSync, rmSync } = require('node:fs');
const { tmpdir } = require('node:os');
const { resolve } = require('node:path');
const { pathToFileURL } = require('node:url');
const { chromium } = require('playwright-core');

const gallery = pathToFileURL(resolve(__dirname, '../index.html')).href;
const platforms = {
  macOS: ['Menu bar', 'Floating widget', 'Desktop app'],
  Windows: ['System tray', 'Floating widget', 'Desktop app'],
  iOS: ['Live Activity', 'Home Screen widget', 'iOS app'],
  Android: ['Notification', 'Home screen widget', 'Android app'],
};
const scan = {
  id: 'scan', title: 'Проверка датасета', current: 32, total: 100,
  metrics: {
    errors: { label: 'Ошибок', value: 7, history: [18, 15, 7] },
    rate: { label: 'Темп', value: 142, history: [12, 41, 142], unit: 'файл/с', precision: 1 },
  },
  view: { main: 'errors', visual: 'rate', secondary: '{rate} файл/с',
    context: 'Проверено {current} из {total}', time: 'none' },
};
const backup = { id: 'backup', title: 'Архивирование', percent: 80 };
const snapshot = { version: 1, featured: scan.id, tasks: [scan, backup] };

let browser;
before(async () => {
  browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH });
});
after(async () => browser?.close());

function galleryTest(name, run, init) {
  test(name, async t => {
    const page = await browser.newPage({ offline: true, reducedMotion: 'reduce' });
    t.after(() => page.close());
    page.setDefaultTimeout(4000);
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    page.on('request', r => {
      if (/^https?:/.test(r.url())) errors.push('Unexpected request to ' + r.url());
    });
    if (init) await page.addInitScript(init);
    // Freeze before navigation. Advance only the page clock, even for polling tests.
    await page.clock.install({ time: new Date('2026-01-01T00:00:00Z') });
    await page.clock.pauseAt(new Date('2026-01-01T00:01:00Z'));
    await page.goto(gallery);
    await page.evaluate(() => document.fonts.ready);
    await run(page, t);
    assert.deepEqual(errors, []);
  });
}

const role = (scope, type, name) => scope.getByRole(type, { name, exact: true });
const button = (scope, name) => role(scope, 'button', name);
const bar = (scope, name) => role(scope, 'progressbar', name);
const choose = (scope, name, label) => role(scope, 'combobox', name).selectOption({ label });
const update = (page, data) => page.evaluate(s => window.progressBar.update(s), data);

async function platform(page, name) {
  const tab = button(page, name);
  await tab.click();
  assert.equal(await tab.getAttribute('aria-pressed'), 'true');
  const regions = platforms[name].map(title => role(page, 'region', title));
  assert.equal(await page.getByRole('region').count(), regions.length);
  for (const region of regions) await region.waitFor();
  return regions;
}

async function layout(page, label) {
  const { width } = page.viewportSize();
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
  assert.ok(overflow <= 1, `${label} at ${width}px needs ${overflow}px horizontal scrolling`);
  const boxes = await page.getByRole('region').evaluateAll(cards => cards.map(c => c.getBoundingClientRect().toJSON()));
  for (const [i, a] of boxes.entries()) {
    assert.ok(a.width && a.height && a.left >= -1 && a.right <= width + 1, `${label} preview ${i} outside viewport`);
    for (const b of boxes.slice(i + 1)) {
      assert.ok(a.right <= b.left + 1 || b.right <= a.left + 1 ||
        a.bottom <= b.top + 1 || b.bottom <= a.top + 1, `${label} previews overlap at ${width}px`);
    }
  }
}

galleryTest('Demo advances, pauses, resets and shows the selected scenario', async page => {
  const [compact, widget] = await platform(page, 'macOS');
  const value = () => bar(widget).getAttribute('aria-valuenow');
  const start = await value();
  await choose(page, 'Simulation speed', '60×');
  await page.clock.runFor(1000);
  const advanced = await value();
  assert.ok(Number(advanced) > Number(start));
  await button(page, 'Pause simulation').click();
  await page.clock.runFor(2000);
  assert.equal(await value(), advanced);
  await button(page, 'Reset simulation').click();
  assert.equal(await value(), start);
  await button(page, 'Segmented').click();
  assert.equal(await button(page, 'Segmented').getAttribute('aria-pressed'), 'true');
  assert.equal(await value(), start);
  await button(compact, 'Toggle process list').click();
  assert.equal(await bar(compact).count(), 0);
  await button(compact, 'Toggle process list').click();
  assert.ok(await bar(compact).count() > 0);
  for (const [scenario, text] of [
    ['Waiting for input', 'Waiting for input'], ['Paused process', 'Paused'],
    ['Failed build', 'Failed'], ['No updates', 'No updates'],
    ['All completed', '100%'], ['No processes', 'No active processes'],
  ]) {
    await choose(page, 'Scenario', scenario);
    await widget.getByText(text, { exact: true }).waitFor();
  }
  await button(page, 'Return to live simulation').click();
  assert.equal(await value(), start);
});

galleryTest('Separate previews, themes, expanded views and phone variants', async page => {
  const background = () => page.evaluate(() => getComputedStyle(document.body).backgroundColor);
  const dark = await background();
  await button(page, 'Light theme').click();
  assert.notEqual(await background(), dark);
  await button(page, 'Dark theme').click();
  assert.equal(await background(), dark);
  for (const [os, names] of Object.entries(platforms)) {
    const [compact, widget] = await platform(page, os);
    await button(compact, 'Expand ' + names[0]).click();
    for (const name of names) {
      if (name !== names[0]) await button(page, 'Next view').click();
      assert.equal(await page.getByRole('region').count(), 1);
      await role(page, 'region', name).waitFor();
    }
    await page.keyboard.press('Escape');
    assert.equal(await page.getByRole('region').count(), 3);
    if (os !== 'iOS' && os !== 'Android') continue;
    const apple = os === 'iOS';
    const size = 'Widget size and appearance';
    const wide = await bar(widget).first().boundingBox();
    await choose(widget, size, apple ? 'Small' : '2 × 2');
    assert.equal(await widget.getByRole('img').count(), 0);
    assert.equal(await bar(widget).count(), 1);
    assert.ok((await bar(widget).boundingBox()).width < wide.width, os + ' small widget');
    await choose(widget, size, apple ? 'Tinted' : '4 × 4');
    assert.ok(await bar(widget).count() > 1);
    if (apple) await choose(widget, size, 'Clear');
    await choose(widget, size, apple ? 'Medium' : '4 × 2');
    await widget.getByRole('img').waitFor();
    assert.ok(Math.abs((await bar(widget).first().boundingBox()).width - wide.width) < 1);
    await choose(compact, 'Presentation', 'Expanded');
    if (apple) assert.equal(await button(compact, 'Toggle Dynamic Island').getAttribute('aria-expanded'), 'true');
    else assert.ok(await bar(compact).count() > 1);
    await choose(compact, 'Presentation', apple ? 'Minimal' : 'Live update');
    assert.equal(await bar(compact).count(), 1);
  }
});

// The two series move in opposite directions. Check the actual plotted line as
// well as its accessible label, so re-labelling the wrong series cannot pass.
async function checkTrace(scope) {
  const plot = role(scope, 'img', /Темп.*142\.0 файл\/с/);
  const rising = await plot.evaluate(svg => {
    const width = svg.viewBox.baseVal.width;
    return [...svg.querySelectorAll('path,polyline')].some(line => {
      const start = line.getPointAtLength(0);
      const end = line.getPointAtLength(line.getTotalLength());
      return start.y > end.y && Math.abs(start.x / width) < 0.01 && Math.abs(end.x / width - 0.32) < 0.01;
    });
  });
  assert.ok(rising, 'Rate should rise from the left edge to 32% of the chart');
}

galleryTest('CLI file import renders the headline, graph and progress independently on every OS', async (page, t) => {
  const dir = mkdtempSync(resolve(tmpdir(), 'progress-test-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const file = resolve(dir, '.progress.json');
  const python = process.env.PYTHON || (process.platform === 'win32' ? 'python' : 'python3');
  const { id, ...fields } = scan;
  const report = (...args) => execFileSync(python, [
    '-B', resolve(__dirname, '../progress.py'), id, ...args,
  ], { cwd: dir, env: { ...process.env, PROGRESS_FILE: '' }, timeout: 10000 });
  const initial = { ...fields, current: 10, metrics: {
    errors: { label: 'Ошибок', value: 18 },
    rate: { label: 'Темп', unit: 'файл/с', precision: 1, value: 12 },
  } };
  report('--json', JSON.stringify(initial), '--focus');
  report('--current', '32', '--set', 'errors=7', 'rate=142');
  await choose(page, 'Scenario', 'Agent data…');
  const dialog = role(page, 'dialog', 'Agent data');
  const [chooser] = await Promise.all([
    page.waitForEvent('filechooser'),
    button(dialog, /Import once|Import JSON file/).click(),
  ]);
  await chooser.setFiles(file);
  await dialog.waitFor({ state: 'hidden' });
  await page.getByText(/Agent snapshot/).waitFor();
  for (const os of Object.keys(platforms)) {
    const [compact, widget, app] = await platform(page, os);
    for (const surface of [compact, widget, app]) {
      const progress = bar(surface, scan.title);
      assert.equal(await progress.getAttribute('aria-valuenow'), '32');
      const filled = await progress.evaluate(track => {
        const bounds = track.getBoundingClientRect();
        return [...track.querySelectorAll('*')].some(child => {
          const box = child.getBoundingClientRect();
          return box.height > 0 && Math.abs(box.left - bounds.left) < 1 &&
            Math.abs(box.width - bounds.width * 0.32) < 1;
        });
      });
      assert.ok(filled, os + ' should fill 32% of the progress bar');
      assert.match(await surface.innerText(), /Ошибок/);
    }
    const headline = widget.getByText('7', { exact: true });
    const number = await headline.boundingBox();
    const progress = await bar(widget, scan.title).boundingBox();
    assert.ok(number.width > 0 && number.y + number.height <= progress.y + 1, os + ' headline');
    await widget.getByText(/142\.0 файл\/с/).waitFor();
    await checkTrace(widget);
    assert.match(await app.innerText(), /Проверено 32 из 100/);
    await checkTrace(app);
    await button(widget, /Проверка датасета.*Running/).click();
    await role(widget, 'heading', 'Measurements').waitFor();
    await role(app, 'heading', scan.title).waitFor();
  }
});

galleryTest('Training presets keep the bar independent of the selected metric on every OS', async page => {
  await choose(page, 'Scenario', 'Agent data…');
  await choose(page, 'Example', 'Training loss');
  await button(page, 'Show snapshot').click();
  const [, desktop] = await platform(page, 'macOS');
  await desktop.getByText('Loss 0.204', { exact: true }).waitFor();
  await role(desktop, 'img', 'Loss by progress, now 0.204').waitFor();
  assert.equal(await bar(desktop).getAttribute('aria-valuenow'), '45');

  await button(page, 'Agent data…').click();
  await choose(page, 'Example', 'Training and validation');
  await button(page, 'Show snapshot').click();
  for (const os of Object.keys(platforms)) {
    const [compact, widget, app] = await platform(page, os);
    for (const surface of [compact, widget, app]) {
      assert.equal(await bar(surface, 'Train image classifier').getAttribute('aria-valuenow'), '50');
      assert.match(await surface.innerText(), /0\.192/);
    }
    await role(widget, 'img', 'Validation by progress, now 0.237').waitFor();
    if (os === 'iOS' || os === 'Android') {
      await choose(widget, 'Widget size and appearance', os === 'iOS' ? 'Small' : '2 × 2');
      assert.equal(await widget.getByRole('img').count(), 0);
      assert.match(await widget.innerText(), /0\.192/);
      assert.equal(await bar(widget).getAttribute('aria-valuenow'), '50');
    }
  }
});

galleryTest('Selection and pinning survive new data, including a change of featured process', async page => {
  await update(page, snapshot);
  const [, widget] = await platform(page, 'Windows');
  await choose(widget, 'Choose process', backup.title);
  await button(widget, 'Pin ' + backup.title).click();
  await update(page, { ...snapshot, featured: backup.id });
  await update(page, { ...snapshot, tasks: [scan, { ...backup, percent: 85 }] });
  assert.equal(await bar(widget, backup.title).getAttribute('aria-valuenow'), '85');
  const [, phone, app] = await platform(page, 'Android');
  await bar(phone, backup.title).waitFor();
  await button(app, 'Pinned').click();
  await button(app, /Архивирование/).click();
  await button(app, 'Unpin ' + backup.title).click();
  await bar(phone, scan.title).waitFor();
  await page.evaluate(() => window.progressBar.reset());
  await button(page, 'Pause simulation').waitFor();
  assert.equal(await bar(page, scan.title).count(), 0);
});

galleryTest('Closing a finished process clears its pin, survives reload and keeps its children', async page => {
  const done = { id: 'group', title: 'Release', current: 77, total: 77, startedAt: 10, updatedAt: 20 };
  const active = { ...backup, parent: done.id, percent: 100, status: 'running' };
  const data = { version: 1, featured: done.id, tasks: [done, active] };
  await update(page, data);
  const [, widget] = await platform(page, 'macOS');
  await button(widget, 'Pin Release').click();
  await button(widget, 'Close Release').click();
  await bar(widget, active.title).waitFor();
  assert.equal(await bar(page, done.title).count(), 0);
  assert.equal(await button(widget, 'Close ' + active.title).count(), 0);
  await update(page, { ...data, tasks: [done, { ...active, percent: 25 }] });
  assert.equal(await bar(widget, active.title).getAttribute('aria-valuenow'), '25');
  await button(page, 'Agent data…').click();
  const payload = await role(page, 'textbox', 'JSON snapshot').inputValue();
  assert.deepEqual(JSON.parse(payload).tasks[0], done);
  await page.reload();
  await update(page, data);
  await bar(widget, active.title).waitFor();
  await update(page, { ...data, tasks: [{ ...done, updatedAt: 30 }, active] });
  await bar(widget, done.title).waitFor();
});

galleryTest('Each platform can close a failed or completed job and wait for new work', async page => {
  await page.setViewportSize({ width: 360, height: 800 });
  for (const os of Object.keys(platforms)) {
    const [, widget] = await platform(page, os);
    const finished = { ...backup, id: 'end', percent: 100 };
    const failed = { id: 'err', title: 'Build', status: 'failed' };
    const data = { version: 1, tasks: [finished, failed], featured: 'err' };
    await update(page, data);
    if (os === 'iOS' || os === 'Android') {
      await choose(widget, 'Widget size and appearance', os === 'iOS' ? 'Small' : '2 × 2');
    }
    await button(widget, 'Close Build').click();
    await button(widget, 'Close ' + finished.title).click();
    await update(page, data);
    assert.equal(await bar(page).count(), 0);
    await widget.getByText('No active processes', { exact: true }).waitFor();
    await update(page, snapshot);
    await bar(widget, scan.title).waitFor();
  }
});

galleryTest('Simulation dismissals apply across previews until reset', async page => {
  const [compact, widget] = await platform(page, 'macOS');
  await choose(page, 'Scenario', 'All completed');
  await button(compact, 'Close Download Llama 3.1').click();
  assert.equal(await bar(page, 'Download Llama 3.1').count(), 0);
  await bar(widget, 'Train image classifier').waitFor();
  await platform(page, 'Windows');
  await button(page, 'Reset simulation').click();
  await bar(role(page, 'region', 'Floating widget'), 'Download Llama 3.1').waitFor();
});

galleryTest('Estimates expire on every OS, can be revised, and give way to a real result', async page => {
  const now = await page.evaluate(() => Date.now() / 1000);
  const job = { id: 'checked', title: 'Compile', status: 'running', percent: 45, eta: 3,
    startedAt: now, updatedAt: now, etaSetAt: now, watchStartedAt: now, staleAfter: 45 };
  const publish = patch => update(page, { version: 1, tasks: [{ ...job, ...patch }] });
  await publish({});
  const [, widget] = await platform(page, 'macOS');
  await widget.getByText('~3s left').waitFor();
  await page.clock.runFor(1000);
  await widget.getByText('~2s left').waitFor();
  await page.clock.runFor(2000);
  for (const os of Object.keys(platforms)) {
    const [, surface, app] = await platform(page, os);
    await surface.getByText('ETA passed').first().waitFor();
    assert.equal(await bar(surface, job.title).getAttribute('aria-valuenow'), '45');
    await app.getByText(/Still running.*new estimate/).waitFor();
    await layout(page, os);
  }
  await publish({ etaSetAt: now + 3, updatedAt: now + 3, eta: 60 });
  await platform(page, 'macOS');
  await widget.getByText('~1m left').waitFor();
  await publish({ status: 'complete', updatedAt: now + 4 });
  await widget.getByText('Done in 4s').waitFor();
  assert.equal(await bar(widget, job.title).getAttribute('aria-valuenow'), '100');
});

galleryTest('Watch preserves last good data, expires it, recovers and stops on Simulation', async page => {
  const [, widget] = await platform(page, 'macOS');
  const write = percent => page.evaluate(value => {
    const task = { id: 'live', title: 'Сборка', percent: value, staleAfter: 3, updatedAt: Date.now() / 1000 };
    window.source = JSON.stringify({ version: 1, tasks: [task] });
  }, percent);
  const progress = () => bar(widget, 'Сборка').getAttribute('aria-valuenow');
  await write(12);
  await choose(page, 'Scenario', 'Agent data…');
  await button(page, 'Watch JSON file…').click();
  await page.getByText(/Watching file/).waitFor();
  assert.equal(await progress(), '12');
  await page.evaluate(() => { window.source = '{"version":'; });
  await page.clock.runFor(1000);
  await page.getByText(/Last valid data/).waitFor();
  assert.equal(await progress(), '12');
  assert.doesNotMatch(await widget.innerText(), /No updates/);
  await page.clock.runFor(2000);
  await widget.getByText('No updates').waitFor();
  assert.equal(await progress(), '12');
  await write(47);
  await page.clock.runFor(1000);
  await page.getByText(/Watching file/).waitFor();
  assert.equal(await progress(), '47');
  assert.doesNotMatch(await widget.innerText(), /No updates/);
  await page.clock.runFor(3000);
  await widget.getByText('No updates').waitFor();
  await button(page, 'Simulation').click();
  const reads = await page.evaluate(() => window.reads);
  await page.clock.runFor(2000);
  assert.equal(await page.evaluate(() => window.reads), reads);
  assert.equal(await bar(widget, 'Сборка').count(), 0);
}, () => {
  // Only the OS picker is simulated. Exercise File.text(), parsing and the real polling loop.
  window.reads = 0;
  window.showOpenFilePicker = async () => [{
    async getFile() {
      window.reads++;
      return new File([window.source], '.progress.json', { type: 'application/json' });
    },
  }];
});

galleryTest('Pasted text stays literal in all previews and pin notices, even at minimum width', async page => {
  const title = 'Проверка "' + 'Кириллический'.repeat(4) + '" & <b data-probe>текст</b>';
  const task = { ...scan, title, note: '<span data-probe>заметка</span>',
    steps: ['Подготовка', 'Проверка'.repeat(7), 'Готово'], step: 2,
    view: { ...scan.view, context: '{note}', secondary: '<i data-probe>{rate}</i>' } };
  await choose(page, 'Scenario', 'Agent data…');
  const field = role(page, 'textbox', 'JSON snapshot');
  await field.fill('{');
  await button(page, 'Show snapshot').click();
  assert.match(await page.getByRole('alert').innerText(), /\S/);
  await field.fill(JSON.stringify({ version: 1, tasks: [task, backup] }));
  await button(page, 'Show snapshot').click();
  for (const os of Object.keys(platforms)) {
    const [compact, widget, app] = await platform(page, os);
    await role(app, 'heading', title).waitFor();
    assert.ok((await app.innerText()).includes(task.note));
    assert.match(await widget.innerText(), /<i data-probe>142\.0<\/i>/);
    assert.equal(await page.locator('[data-probe]').count(), 0);
    for (const [width, height] of [[1920, 1080], [1001, 600], [300, 520]]) {
      await page.setViewportSize({ width, height });
      await layout(page, os);
      const chart = await widget.getByRole('img').boundingBox();
      const progress = await bar(widget, title).boundingBox();
      assert.ok(chart.width > 0 && chart.height > 0 && chart.y + chart.height <= progress.y + 1,
        `${os} chart obscures progress at ${width}px`);
      if (os === 'Windows') {
        for (const tray of [compact, widget]) {
          const clock = await tray.getByText(/\d+:\d+ AM/).boundingBox();
          const card = await tray.boundingBox();
          assert.ok(clock.x + clock.width <= card.x + card.width + 1, 'Clock clipped at ' + width + 'px');
        }
      }
    }
    if (os === 'macOS') {
      await button(widget, 'Pin ' + title).click();
      assert.equal(await page.getByRole('status').innerText(), 'Pinned ' + title);
    }
  }
});

galleryTest('Custom presets, keyboard movement, and independent readings on tiny surfaces', async page => {
  await page.keyboard.press('?');
  await button(page, 'Open agent data').click();
  await choose(page, 'Example', 'Multiple metrics');
  await button(page, 'Show snapshot').click();
  const [menu, widget] = await platform(page, 'macOS');
  const handle = role(widget, 'group', /Move widget with arrow keys/);
  const start = await handle.boundingBox();
  await handle.press('ArrowDown');
  assert.ok((await handle.boundingBox()).y > start.y);
  await button(widget, 'Pin Validate dataset').click();
  await button(menu, 'Validate dataset · Errors 7').waitFor();
  const [island, phone] = await platform(page, 'iOS');
  assert.equal(await button(island, 'Toggle Dynamic Island').innerText(), 'Errors 7');
  await choose(phone, 'Widget size and appearance', 'Small');
  await phone.getByText('Errors', { exact: true }).waitFor();
  assert.equal(await bar(phone).getAttribute('aria-valuenow'), '32');

  await button(page, 'Agent data…').click();
  await choose(page, 'Example', 'Custom stages');
  await button(page, 'Show snapshot').click();
  const [, desktop] = await platform(page, 'macOS');
  assert.equal(await bar(desktop).getAttribute('aria-valuenow'), null);
  await desktop.getByText('Check · 2 of 3').waitFor();
  await desktop.getByText('97% quality').waitFor();
  await desktop.getByText('Upload', { exact: true }).waitFor();
  assert.equal(await desktop.getByRole('img').count(), 0);
});

galleryTest('Subtasks link to a parent, can be pinned, and disappear safely on replacement', async page => {
  const parent = { id: 'group', title: 'Release', steps: ['Build', 'Test'], step: 2 };
  const child = { ...scan, parent: 'group' };
  await update(page, { version: 1, tasks: [parent, child] });
  const [, widget, app] = await platform(page, 'macOS');
  await button(app, 'View ' + scan.title).click();
  await role(app, 'heading', scan.title).waitFor();
  await button(app, 'Pin ' + scan.title).click();
  await bar(widget, scan.title).waitFor();
  await button(app, 'Release').click();
  await role(app, 'heading', 'Release').waitFor();
  await update(page, { version: 1, tasks: [{ ...parent, status: 'complete' }] });
  await bar(widget, 'Release').waitFor();
  assert.equal(await bar(widget).getAttribute('aria-valuenow'), '100');
  assert.equal(await bar(page, scan.title).count(), 0);
  await button(app, 'History').click();
  await button(app, /Release.*Completed/).waitFor();
});
