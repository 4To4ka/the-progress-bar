// The reporter and the HTML file do not require Node. Only browser tests need Playwright.
const { spawnSync } = require('node:child_process');
const { readdirSync } = require('node:fs');
const path = require('node:path');

const python = process.env.PYTHON || (process.platform === 'win32' ? 'python' : 'python3');
const options = {
  cwd: path.join(__dirname, '..'),
  env: { ...process.env, PYTHON: python },
  stdio: 'inherit'
};

function run(command, ...args) {
  const result = spawnSync(command, args, options);
  if (result.error) console.error(result.error.message);
  if (result.status !== 0) process.exitCode = 1;
}

// Report failures in all layers on a single run.
run(python, '-B', '-m', 'unittest', 'discover', '-s', 'tests', '-v');
for (const name of readdirSync(__dirname).filter(name => name.endsWith('.test.cjs')).sort()) {
  run(process.execPath, path.join(__dirname, name));
}
if (!process.argv.includes('--core')) run(process.execPath, 'tests/browser.cjs');
