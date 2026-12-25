import { getAllContexts, type Component } from 'svelte';
import { mountAtAnchor } from '../../lib/mount';
import { pollClientBuild, reloadForMissingFile } from '../../lib/version-watch/version-watch.svelte';

export interface LazyModule<M> {
  readonly loaded: M | null;
  load(): Promise<M>;
}

const FILES = new Map<string, LazyModule<unknown>[]>();

export function lazyFailed(err: unknown): void {
  console.error('a screen of a plugin could not be loaded', err);
  void pollClientBuild();
}

export function lazyModule<M>(loader: () => Promise<M>, owner: string): LazyModule<M> {
  let loaded: M | null = null;
  let pending: Promise<M> | null = null;
  const file: LazyModule<M> = {
    get loaded() { return loaded; },
    load: () => (pending ??= loader().then(
      (mod) => (loaded = mod),
      (err: unknown) => {
        pending = null;
        reloadForMissingFile();
        throw err;
      },
    )),
  };
  FILES.set(owner, [...(FILES.get(owner) ?? []), file]);
  return file;
}

let presses = 0;

export async function openLazy<M>(file: LazyModule<M>, open: (mod: M) => unknown): Promise<void> {
  const press = ++presses;
  try {
    const mod = await file.load();
    if (press === presses) await open(mod);
  } catch (err) {
    lazyFailed(err);
  }
}

export async function preloadLazy(owner: string): Promise<void> {
  for (const file of FILES.get(owner) ?? []) {
    try {
      await file.load();
    } catch (err) {
      console.warn(`plugin ${owner}: a screen could not be fetched ahead`, err);
    }
  }
}

export function lazyComponent<P extends Record<string, any> = Record<string, any>>(
  loader: () => Promise<{ default: Component<P, any> }>,
  owner: string,
): Component<P> {
  const file = lazyModule(loader, owner);
  return ((anchor: Parameters<Component<P>>[0], props: P) => {
    if (file.loaded) return file.loaded.default(anchor, props);
    const context = getAllContexts();
    const place: Node = anchor as unknown as Node;
    let dispose: (() => void) | null = null;
    $effect(() => {
      let active = true;
      file.load().then((mod) => {
        if (!active || !place.parentNode) return;
        dispose = mountAtAnchor(
          place.parentNode as Element,
          place,
          mod.default as Component<Record<string, unknown>, Record<string, unknown>>,
          props as Record<string, unknown>,
          context,
        );
      }).catch(lazyFailed);
      return () => {
        active = false;
        if (dispose) {
          const stop = dispose;
          dispose = null;
          stop();
        }
      };
    });
    return {};
  }) as unknown as Component<P>;
}
