'use strict';

const assert = require('node:assert/strict');
const { Blob } = require('node:buffer');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test } = require('node:test');
const vm = require('node:vm');

// Run the gallery's own model and HTML formatters up to the DOM rendering code.
const html = readFileSync(join(__dirname, '..', 'index.html'), 'utf8');
const start = html.indexOf('<script>');
const end = html.indexOf('function renderTop(', start);
assert.ok(start >= 0 && end > start, 'Gallery script not found');
const gallery = new vm.Script(html.slice(start + '<script>'.length, end), {
  filename: 'index.html', lineOffset: html.slice(0, start).split('\n').length - 1
});
const now = 1_750_000_000;

function openGallery() {
  // initAgent registers the snapshot API and attaches handlers to form fields.
  const page = {
    Date: { now: () => now * 1000 }, Blob, window: {},
    document: { getElementById: () => ({}) },
    renderConsole() {}, renderScenes() {}
  };
  gallery.runInNewContext(page);
  page.initAgent();
  return page;
}

const { parseSnapshot, displayData, summaryValue, bar, figure, reading, details, timeLeft } = openGallery();
const job = (fields = {}) => ({ id: 'job', title: 'Check', ...fields });
const snapshot = (...tasks) => ({ version: 1, tasks });
const task = fields => Object.values(parseSnapshot(snapshot(job(fields))).tasks)[0];
const headline = t => displayData(t).big.replace(/<[^>]*>/g, '');

test('preset contract shared with the reporter and terminal', () => {
  const { cases, invalid } = require('./presets.json');
  for (const example of cases) {
    const t = task(example.fields);
    const label = JSON.stringify(example.fields);
    assert.equal(headline(t), example.headline, label);
    assert.equal(displayData(t).metric, example.secondary, label);
    assert.equal(displayData(t).context, example.context, label);
    assert.equal(t.readout.visual, example.visual, label);
    assert.equal(t.glyph, example.icon, label);
    assert.equal(t.color === 'blu' ? 'blue' : t.color, example.accent, label);
    const samples = example.fields.metrics?.[example.visual]?.history;
    if (samples?.length > 1) assert.equal(t.samples.length, samples.length, label);
    if (example.visual === 'none') assert.equal(figure(t, 'test'), '', label);
  }
  for (const fields of invalid) assert.throws(() => task(fields), { name: 'Error' }, JSON.stringify(fields));
});

test('a preset binds to its own series without changing unrelated data', () => {
  const fields = {
    preset: 'loss', value: 12, label: 'Count',
    metrics: { rate: { history: [5, 6, 9] }, loss: { history: [.7, .3], precision: 3 } }
  };
  const t = task(fields);
  assert.equal(headline(t), '0.300');
  assert.equal(displayData(t).caption, 'Loss');
  assert.match(figure(t, 'test'), /Loss over time, now 0\.300/);
  assert.match(details(t), /Count<\/dt><dd class="num">12/);
  const known = task({ ...fields, percent: 45, view: { visual: 'rate' } });
  assert.equal(headline(known), '45%');
  assert.equal(displayData(known).metric, 'Loss 0.300');
  assert.match(figure(known, 'test'), /rate by progress, now 9/);
  assert.equal(known.samples.length, 3);
  assert.equal(fields.metrics.loss.label, undefined);
});

test('legacy displays keep their readings with explicit, auto and omitted display', () => {
  for (const [mode, fields, main, secondary] of [
    ['speed', { value: 42, metricUnit: 'MB/s', current: 3, total: 4 }, '75%', '42 MB/s'],
    ['loss', { label: 'Loss', value: 0.204, current: 9, total: 20 }, '45%', 'Loss 0.204'],
    ['metric', { value: -7, label: 'Temperature', metricUnit: '°C' }, '-7', 'Temperature °C'],
    ['count', { current: 12842, unit: 'files' }, '12,842', 'files'],
    ['steps', { steps: ['Build', 'Test'], step: 2 }, 'Stage 2 of 2', 'Test'],
    ['progress', { percent: 29, note: 'Writing' }, '29%', '']
  ]) {
    for (const display of [mode, 'auto', undefined]) {
      const t = task(display ? { ...fields, display } : fields);
      assert.equal(t.display, mode);
      assert.equal(headline(t), main);
      assert.equal(displayData(t).metric, secondary);
    }
  }
  assert.equal(task({ label: 'LOSS', history: [1, 0.9] }).display, 'loss');
  assert.equal(task({ history: [0, 3], metricUnit: 'items/min' }).display, 'speed');
  assert.equal(task({ current: 1, total: 2 }).display, 'progress');
  assert.equal(task({ note: 'Starting' }).progress, null);
});

test('main, measured progress and chart source can all differ', () => {
  const fields = {
    current: 3200, total: 10000, unit: 'files',
    metrics: {
      errors: { label: 'Ошибок', value: 7, history: [0, 7] },
      rate: { label: 'Темп', unit: 'файл/с', precision: 1, history: [98, 151, 142] }
    }
  };
  const view = { main: 'errors', visual: 'rate', context: '{current} / {total} {unit}', secondary: '{rate} файл/с' };
  const t = task({ ...fields, view });
  assert.equal(headline(t), '7');
  assert.equal(displayData(t).caption, 'Ошибок');
  assert.equal(summaryValue(t), 'Ошибок 7');
  assert.equal(displayData(t).context, '3,200 / 10,000 files');
  assert.equal(displayData(t).metric, '142.0 файл/с');
  assert.match(bar(t), /aria-valuenow="32"/);
  assert.match(figure(t, 'test'), /Темп by progress, now 142\.0 файл\/с/);
  assert.equal(t.samples.length, 3);
  assert.match(details(t), /142\.0 файл\/с/);

  const changed = task({ ...fields, percent: 18, view: { main: 'current', visual: 'none' } });
  assert.equal(headline(changed), '3,200');
  assert.equal(displayData(changed).caption, 'files');
  assert.match(bar(changed), /aria-valuenow="18"/);
  assert.equal(figure(changed, 'test'), '');
  assert.equal(headline(task(fields)), '32%');
  assert.equal(headline(task({ ...fields, view: { main: 'percent', visual: 'rate' } })), '32%');
});

test('auto selects a reading and a figure independently as data becomes available', () => {
  const view = { main: 'auto', visual: 'auto' };
  const staged = { view, steps: ['Read', 'Write'], step: 2 };
  assert.equal(headline(task({ view })), 'Running');
  assert.equal(headline(task(staged)), 'Write');
  const counted = { ...staged, current: 0 };
  assert.equal(headline(task(counted)), '0');
  assert.match(figure(task(counted), 'test'), /Read[\s\S]*Write/);
  const measured = { ...counted, metrics: { status: { history: [2, 5] }, reports: 1 } };
  assert.equal(headline(task(measured)), '5');
  const bounded = task({ ...measured, total: 10 });
  assert.equal(headline(bounded), '0%');
  assert.match(figure(bounded, 'test'), /status by progress, now 5/);
});

test('a legacy value remains selectable even for a non-chart display', () => {
  for (const display of ['progress', 'count', 'steps']) {
    const t = task({
      display, current: 7, steps: ['Check'], label: 'Delay', metricUnit: 's',
      history: [15, 33], value: 33, view: { main: 'value', visual: 'value' }
    });
    assert.equal(headline(t), '33');
    assert.equal(summaryValue(t), 'Delay 33 s');
    assert.match(figure(t, 'test'), /Delay over time, now 33 s/);
  }
});

test('precision applies to the reading, placeholders and measurement list', () => {
  for (const [value, precision, expected] of [[-2.7, 0, '-3'], [1234.5, 2, '1,234.50'], [0, 6, '0.000000']]) {
    const t = task({
      metrics: { 'x-2': { value, precision, label: 'Distance', unit: 'm' }, count_1: 0 },
      view: { main: 'x-2', secondary: '{x-2} + {count_1} = {x-2}' }
    });
    assert.equal(headline(t), expected);
    assert.equal(displayData(t).caption, 'Distance · m');
    assert.equal(displayData(t).metric, `${expected} + 0 = ${expected}`);
    assert.ok(details(t).includes(`${expected} m`));
  }
});

test('templates resolve task and stage fields once, leaving unknown amounts unmeasured', () => {
  const t = task({
    note: 'Keep {title}', steps: ['Read', 'Write'], step: 2, value: 0,
    view: { main: 'stage', visual: 'steps', secondary: '{title} {note} {value}', context: '{stage} {step}/{steps} {percent} {current}/{total}' }
  });
  assert.equal(headline(t), 'Write');
  assert.equal(displayData(t).metric, 'Check Keep {title} 0');
  assert.equal(displayData(t).context, 'Write 2/2 — —/—');
  assert.match(figure(t, 'test'), /Read[\s\S]*Write/);
  assert.doesNotMatch(bar(t), /aria-valuenow/);
  assert.equal(headline(task({ steps: ['Read', 'Write'], view: { main: 'stage' } })), 'Read');
  const done = task({ steps: ['Read', 'Write'], step: 1, status: 'complete', view: { main: 'stage', context: '{percent}%' } });
  assert.equal(headline(done), 'Write');
  assert.equal(displayData(done).context, '100%');
});

test('a chart needs two observations, handles flat data and appends a distinct latest value once', () => {
  for (const metric of [0, { history: [0] }, { history: [1], value: 1 }]) {
    assert.equal(figure(task({ metrics: { x: metric } }), 'test'), '');
  }
  for (const [history, value, count] of [[[2, 1], 0, 3], [[0, 0], 0, 2], [[-1, 0], 0, 2]]) {
    const t = task({ metrics: { x: { history, value } } });
    assert.equal(headline(t), '0');
    assert.equal(t.samples.length, count);
    const chart = figure(t, 'test');
    assert.match(chart, /over time, now 0/);
    assert.doesNotMatch(chart, /NaN|Infinity|undefined/);
  }
  assert.equal(headline(task({ metrics: { x: { label: 'Pending' } } })), '—');
});

test('ETA and elapsed time respect the selected mode and observed timestamps', () => {
  const fields = { eta: 92, startedAt: now - 61, updatedAt: now - 30 };
  for (const [time, expected] of [['auto', '~1m 32s left'], ['eta', '~1m 32s left'], ['elapsed', '1m 1s elapsed'], ['none', '']]) {
    assert.equal(timeLeft(task({ ...fields, view: { time } })), expected);
  }
  assert.equal(timeLeft(task({ elapsed: 0, startedAt: now - 42 })), '0s elapsed');
  assert.equal(timeLeft(task({ elapsed: 42, view: { time: 'eta' } })), '');
  assert.equal(timeLeft(task({ eta: 42, view: { time: 'elapsed' } })), '');
  assert.equal(timeLeft(task({ ...fields, status: 'complete' })), 'Done in 31s');
  assert.equal(timeLeft(task({ ...fields, status: 'complete', view: { time: 'none' } })), 'Completed');
});

test('a timestamped estimate counts down independently and never completes the job', () => {
  const page = openGallery();
  const render = fields => page.window.progressBar.update(snapshot(job({
    eta: 10, etaSetAt: now, updatedAt: now, percent: 30, staleAfter: 30, ...fields
  })));
  const read = () => page.createModel().featured;
  const tick = seconds => {
    page.Date.now = () => (now + seconds) * 1000;
    page.tickAgent();
  };
  render({});
  tick(6);
  assert.equal(timeLeft(read()), '~4s left');
  render({ updatedAt: now + 6 });
  assert.equal(timeLeft(read()), '~4s left');
  tick(10);
  assert.equal(timeLeft(read()), 'ETA passed');
  assert.equal(read().status, 'running');
  assert.equal(read().progress, .3);
  assert.match(details(read()), /No final result yet/);
  render({ watchStartedAt: now });
  assert.match(details(read()), /Still running/);
  render({ etaSetAt: now + 10, eta: 5, updatedAt: now + 10 });
  assert.equal(timeLeft(read()), '~5s left');
  tick(40);
  assert.equal(timeLeft(read()), 'No updates');
  assert.doesNotMatch(details(read()), /ETA passed/);
  for (const time of ['none', 'elapsed']) {
    render({ updatedAt: now + 40, view: { time } });
    assert.doesNotMatch(details(read()), /ETA passed|new estimate/);
  }
});

test('only running tasks expire and stale data keeps its last reading without an ETA', () => {
  const fields = { updatedAt: now - 10, staleAfter: 10, eta: 10, percent: 25 };
  assert.equal(task({ ...fields, staleAfter: 11 }).status, 'running');
  assert.equal(task(fields).status, 'stale');
  for (const status of ['paused', 'waiting', 'failed', 'stale', 'complete']) {
    const t = task({ ...fields, status });
    assert.equal(t.status, status);
    assert.equal(t.eta, null);
  }
  const page = openGallery();
  page.window.progressBar.update(snapshot(job({
    ...fields, updatedAt: now, metrics: { status: 5 }, view: { main: 'status' }
  })));
  assert.equal(headline(page.createModel().featured), '5');
  page.Date.now = () => (now + 10) * 1000;
  page.tickAgent();
  const expired = page.createModel().featured;
  assert.equal(headline(expired), '5');
  assert.equal(timeLeft(expired), 'No updates');
  assert.equal(expired.progress, 0.25);
});

test('featured children link to a top-level parent and stay out of both top-level lists', () => {
  const page = openGallery();
  const data = snapshot(job({ id: 'child', parent: 'job', metrics: { reports: 4 } }),
    job(), job({ id: 'done', percent: 100 }));
  page.window.progressBar.update({ ...data, featured: 'child' });
  const { active, history, tasks, featured } = page.createModel();
  assert.equal(headline(featured), '4');
  assert.deepEqual([...active], [featured.parent]);
  assert.deepEqual([...tasks[featured.parent].children], [featured.id]);
  assert.equal(history.length, 1);
  assert.equal(tasks[history[0]].status, 'complete');
});

test('text in attributes, measurements, steps and templates is escaped exactly once', () => {
  const unsafe = `<tag a="'">&`;
  const encoded = '&lt;tag a=&quot;&#39;&quot;&gt;&amp;';
  const t = task({
    title: unsafe, note: unsafe, steps: [unsafe], unit: unsafe,
    metrics: { x: { label: unsafe, history: [0, 1], unit: unsafe } },
    view: { main: 'x', secondary: '{stage} {unit}', context: unsafe + ' {title} {note}' }
  });
  assert.equal(displayData(t).metric, [encoded, encoded].join(' '));
  assert.equal(displayData(t).context, [encoded, encoded, encoded].join(' '));
  for (const markup of [details(t), reading(t, 'test'), bar(t), figure(t, 'test')]) {
    assert.ok(markup.includes(encoded));
    assert.doesNotMatch(markup, /<tag|&amp;lt;/);
  }
});

test('valid boundary lengths count Unicode characters and permit full histories', () => {
  const key = 'x'.repeat(40);
  const t = task({
    id: 'a'.repeat(48), title: '😀'.repeat(120), steps: Array(32).fill('測'.repeat(60)), step: 32,
    history: Array(256).fill(0), metrics: { [key]: { history: Array(90).fill(1) } },
    view: { main: key, visual: key, context: '😀'.repeat(160) }
  });
  assert.equal(headline(t), '1');
  assert.equal(t.samples.length, 90);
  assert.equal(displayData(t).context, '😀'.repeat(160));
});

test('malformed snapshots, invalid parent relationships and oversized updates fail atomically', () => {
  const page = openGallery();
  const { update } = page.window.progressBar;
  update(snapshot(job({ percent: 13 })));
  const jobs = Array.from({ length: 100 }, (_, id) => job({ id: String(id) }));
  assert.equal(parseSnapshot(snapshot(...jobs)).active.length, 100);
  // Distinguish a byte limit from a JavaScript string length limit.
  const oversized = snapshot(...jobs.map(t => ({ ...t, steps: Array(32).fill('測'.repeat(60)) })));
  assert.ok(JSON.stringify(oversized).length < 512 * 1024);
  assert.ok(Buffer.byteLength(JSON.stringify(oversized)) > 512 * 1024);
  for (const invalid of [
    { version: 2, tasks: [] }, { version: 1, tasks: {} }, snapshot(null), snapshot(job(), job()),
    { ...snapshot(job()), featured: 'missing' }, snapshot(job({ parent: 'job' })), snapshot(job({ parent: 'missing' })),
    snapshot(job(), job({ id: 'a', parent: 'job' }), job({ id: 'b', parent: 'a' })),
    snapshot(...jobs, job()), oversized
  ]) {
    assert.throws(() => update(invalid), { name: 'Error' });
    assert.equal(headline(page.createModel().featured), '13%');
  }
});

test('invalid task and presentation data is rejected before formatting', () => {
  const badFields = [
    { id: 'x'.repeat(49) }, { id: '" onclick="' }, { title: ' ' }, { title: '😀'.repeat(121) },
    { current: true }, { current: -1 }, { total: 0 }, { current: 3, total: 2 }, { percent: 101 }, { percent: -1 },
    { eta: -1 }, { etaSetAt: -1 }, { watchStartedAt: 'bad' },
    { elapsed: -1 }, { staleAfter: 0 }, { steps: Array(33).fill('x') },
    { step: 1 }, { steps: ['x'], step: 0 }, { steps: ['x'], step: 2 }, { steps: ['x'], step: 1.1 },
    { status: 'constructor' }, { display: 'unknown' }, { display: 'count' }, { display: 'steps' }, { display: 'loss' },
    { display: 'speed', value: -1 }, { value: -1, metricUnit: 'GB/s' }, { history: [-1, 1], metricUnit: 'items/sec' },
    { value: Infinity }, { history: [NaN] }, { history: Array(257).fill(1) },
    { metrics: [] }, { view: [] }, { metrics: { x: false } }, { metrics: { x: { unit: 1 } } },
    ...['status', 'display', 'steps', 'history', 'metrics', 'view'].map(key => ({ [key]: null })),
    ...['current', 'value', 'steps', 'none', 'auto', '__proto__', 'constructor', 'prototype', '1x', 'x'.repeat(41)]
      .map(key => ({ metrics: { [key]: 1 } })),
    ...[{ value: 1e16 }, { history: Array(91).fill(1) }, { history: ['1'] }, { precision: -1 },
      { precision: 1.5 }, { precision: 7 }, { precision: true }, { style: 'color:red' }].map(x => ({ metrics: { x } })),
    ...[{ main: 'unknown' }, { visual: 'unknown' }, { time: 'clock' }, { icon: '<svg>' }, { accent: 'url()' },
      { html: '<b>' }, { context: 'x'.repeat(161) }, { secondary: '{note' }, { context: '{{value}}' },
      { secondary: '{value.toString()}' }, { context: '{constructor}' }, { context: '{missing}' }].map(view => ({ view }))
  ];
  for (const fields of badFields) assert.throws(() => task(fields), { name: 'Error' }, JSON.stringify(fields));
});
