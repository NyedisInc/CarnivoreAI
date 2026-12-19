import fs from 'node:fs';
import path from 'node:path';

export function appCssPaths(repoRoot: string): string[] {
    const manifest = path.join(repoRoot, 'tests', 'fixtures', 'app_css_files.json');
    const { files } = JSON.parse(fs.readFileSync(manifest, 'utf8')) as { files: string[] };
    return files.map((name) => `client/css/${name}`);
}

export function readAppCss(repoRoot: string): string {
    return appCssPaths(repoRoot).map((rel) => fs.readFileSync(path.join(repoRoot, rel), 'utf8')).join('');
}
