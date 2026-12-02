import {createHash} from 'node:crypto';
import {execFileSync} from 'node:child_process';
import {copyFileSync, readFileSync, statSync, rmSync, mkdirSync, writeFileSync, existsSync} from 'node:fs';

// Next exports GET route handlers as extensionless files, even with trailingSlash.
// Directory indexes are required for GitHub Pages to serve HTML at /commercial/.
const route = existsSync('out/commercial/strategy') ? 'out/commercial/strategy' : 'out/commercial';
if (statSync(route).isFile()) {
  const html = readFileSync(route, 'utf8');
  if (!html.toLowerCase().startsWith('<!doctype html')) throw Error('Invalid commercial export');
  rmSync(route);
  mkdirSync(route);
  writeFileSync(`${route}/index.html`, html);
}
// Cached static route handlers can leave an empty export directory.
if (!existsSync(`${route}/index.html`)) {
 const body = '.next/server/app/commercial/strategy.body';
 if (route !== 'out/commercial/strategy' || !existsSync(body)) throw Error('Missing commercial route export');
 const cached = readFileSync(body, 'utf8');
 if (!cached.toLowerCase().startsWith('<!doctype html') || !cached.includes('/commercial/strategy/')) throw Error('Invalid cached strategy export');
 writeFileSync(`${route}/index.html`, cached);
}
const html = readFileSync(`${route}/index.html`, 'utf8');
// A Pages CNAME makes the site root-mounted. Project-path asset URLs would 404.
if (existsSync('CNAME') && readFileSync('CNAME', 'utf8').trim() === 'main-hall.ru' &&
    html.includes('/mainhall-platform/')) {
  throw Error('Commercial export contains GitHub project-path URLs on a root custom domain');
}
const paths = [...html.matchAll(/(?:src|href)="((?:\/mainhall-platform)?\/legacy-mainhall\/assets\/[^"#]+)"/g)];
if (!paths.length) throw Error('Commercial assets missing from export');
for (const [, path] of paths) {
  if (!existsSync('out' + path.replace('/mainhall-platform', ''))) throw Error(`Missing exported asset: ${path}`);
}
console.log(`Commercial export ready: ${paths.length} local asset references verified`);

const photoReplacements = JSON.parse(readFileSync('data/photo-replacements/manifest.json', 'utf8'));
mkdirSync('out/images/nmarket', { recursive: true });
for (const photo of photoReplacements) {
  const file = photo.path.split('/').pop();
  if (!/^[a-f0-9]{24}\.jpg$/.test(file)) throw Error('Invalid photograph filename: ' + file);
  const original = 'data/photo-replacements/' + file;
  const digest = createHash('sha256').update(readFileSync(original)).digest('hex');
  if (digest !== photo.sha256) throw Error('Unexpected developer photograph: ' + original);
  for (const path of [photo.path, ...(photo.aliases ?? [])]) {
    if (!/^\/images\/nmarket\/[a-f0-9]{24}\.jpg$/.test(path)) throw Error('Invalid photograph path: ' + path);
    copyFileSync(original, 'out' + path);
  }
}

// Reproduce the reviewed watermark repairs after all original/source overlays.
// Publishing builds are strict. CI previews that intentionally omit the 1.7 GB
// catalogue may opt out of missing files; their receipt explicitly stays incomplete.
const cleanupManifest = 'data/watermark-cleanup/manifest.json.gz';
if (existsSync(cleanupManifest)) {
  const args = ['scripts/restore-watermarked-media.py', '--site-root', 'out', '--apply', '--manifest', cleanupManifest];
  if (process.env.MAINHALL_ALLOW_INCOMPLETE_MEDIA === '1') args.push('--allow-missing');
  execFileSync('python3', args, { stdio: 'inherit' });
}
