import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const MANIFEST = path.join(ROOT, 'tests', 'fixtures', 'app_css_files.json');

export function appCssFiles() {
    return JSON.parse(fs.readFileSync(MANIFEST, 'utf8')).files;
}

export function readAppCss() {
    const dir = path.join(ROOT, 'client', 'css');
    return appCssFiles().map((name) => fs.readFileSync(path.join(dir, name), 'utf8')).join('');
}
