
let version = $state(0);

export function readPluginManifestVersion(): number {
  return version;
}

export function bumpPluginManifestVersion(): void {
  version += 1;
}
