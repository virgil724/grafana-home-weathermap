// Guards for plugin metadata that has broken real installs: files a bundle
// test never exercises, so they are checked as files.
import fs from 'fs';
import path from 'path';
import pluginJson from './plugin.json';

const repoRoot = path.join(__dirname, '..');

const sourceFiles = (dir: string): string[] =>
  fs.readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      return sourceFiles(full);
    }
    return /\.tsx?$/.test(entry.name) && !/\.test\.tsx?$/.test(entry.name) ? [full] : [];
  });

// #41: built-in node icons were loaded from public/plugins/knightss27-weathermap-panel/,
// the original plugin's id, so every built-in icon 404'd after the rename.
// Any asset path the code builds must use this plugin's id.
test('asset paths use the plugin id from plugin.json (#41)', () => {
  const wrongIds: string[] = [];
  for (const file of sourceFiles(__dirname)) {
    for (const [, id] of fs.readFileSync(file, 'utf8').matchAll(/public\/plugins\/([\w-]+)\//g)) {
      if (id !== pluginJson.id) {
        wrongIds.push(`${path.relative(repoRoot, file)}: ${id}`);
      }
    }
  }
  expect(wrongIds).toEqual([]);
});

// Home Weathermap fork: upstream compared grafanaDependency with its compatibility
// workflow, which this fork does not run. The Grafana this fork ships in (Dockerfile)
// must satisfy the declared minimum instead.
test('the Grafana in the Dockerfile satisfies grafanaDependency', () => {
  const declared = pluginJson.dependencies.grafanaDependency.match(/^>=(\d+\.\d+\.\d+)$/)?.[1];
  const dockerfile = fs.readFileSync(path.join(repoRoot, 'Dockerfile'), 'utf8');
  const shipped = dockerfile.match(/^FROM grafana\/grafana:(\d+\.\d+\.\d+)@sha256:/m)?.[1];
  const byVersion = (a: string, b: string) => a.localeCompare(b, undefined, { numeric: true });

  expect(declared).toBeDefined();
  expect(shipped).toBeDefined();
  expect(byVersion(shipped!, declared!)).toBeGreaterThanOrEqual(0);
});

// Grafana's plugin review (1.6.23) rejected a document-wide lookup: the SVG
// export called document.getElementById() to find the panel's map. A global
// query can match another panel's elements or Grafana's own, so plugin code
// reaches its elements through refs. Creating a detached element
// (document.createElement for text measuring) is not a query and is allowed.
test('plugin code does not query the global document', () => {
  const globalQuery =
    /\b(?:window\.)?document\s*\.\s*(?:getElementById|getElementsBy\w+|querySelector(?:All)?|body|head|documentElement|activeElement|forms|images|links)\b/;
  const offenders: string[] = [];
  const testHelpers = path.join(__dirname, 'test') + path.sep;
  for (const file of sourceFiles(__dirname)) {
    if (file.startsWith(testHelpers)) {
      continue;
    }
    fs.readFileSync(file, 'utf8')
      .split('\n')
      .forEach((line, i) => {
        // Comments may mention the old pattern to explain why it is gone.
        const code = line.replace(/\/\/.*$/, '');
        if (!/^\s*\*/.test(code) && globalQuery.test(code)) {
          offenders.push(`${path.relative(repoRoot, file)}:${i + 1}: ${line.trim()}`);
        }
      });
  }
  expect(offenders).toEqual([]);
});
