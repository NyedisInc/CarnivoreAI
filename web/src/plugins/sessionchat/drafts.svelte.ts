import { SvelteMap } from 'svelte/reactivity';

export const MAX_DRAFTS = 40;
export const MAX_STORED_CHARS = 50_000;
export const DRAFTS_KEY = 'carnivore.sessionchat.drafts.v1';
export const DRAFT_KEY_PREFIX = 'carnivore.sessionchat.draft.v2.';

export function draftKey(session: string): string {
  return DRAFT_KEY_PREFIX + session;
}

export type DraftStorage = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'> & Partial<Pick<Storage, 'key' | 'length'>>;

export interface SentRecord {
  id: string;
  text: string;
  at?: number;
  stopped?: boolean;
  diverged?: boolean;
}

interface Entry {
  text: string;
  sent: SentRecord | null;
  touched: number;
}

function isEntry(value: unknown): value is Entry {
  const entry = value as Partial<Entry> | null;
  return typeof entry === 'object' && entry !== null && typeof entry.text === 'string'
    && (entry.sent === null || (typeof entry.sent === 'object' && typeof entry.sent.id === 'string' && typeof entry.sent.text === 'string'));
}

function parseEntry(raw: string | null): Entry | null {
  if (raw === null) return null;
  try {
    const parsed: unknown = JSON.parse(raw);
    if (!isEntry(parsed)) return null;
    return { text: parsed.text, sent: parsed.sent ?? null, touched: typeof parsed.touched === 'number' ? parsed.touched : 0 };
  } catch {
    return null;
  }
}

export class Drafts {
  private readonly known = new Map<string, Entry | null>();
  private readonly versions = new SvelteMap<string, number>();
  private started = false;

  constructor(private readonly storage: DraftStorage | null = browserStorage(), private readonly now: () => number = Date.now) {}

  get(key: string): string {
    return this.entry(key)?.text ?? '';
  }

  sentOf(key: string): SentRecord | null {
    return this.entry(key)?.sent ?? null;
  }

  set(key: string, text: string): void {
    const sent = this.sentOf(key);
    const changed = sent && !sent.diverged && !text.startsWith(sent.text) ? { ...sent, diverged: true } : sent;
    this.write(key, { text, sent: changed });
  }

  setSent(key: string, sent: SentRecord | null): void {
    this.write(key, { text: this.get(key), sent });
  }

  clear(): void {
    this.begin();
    for (const key of [...this.known.keys()]) this.storage?.removeItem(draftKey(key));
    this.storage?.removeItem(DRAFTS_KEY);
    const keys = [...this.known.keys()];
    this.known.clear();
    for (const key of keys) this.bump(key);
  }

  adopt(storageKey: string | null, raw: string | null): void {
    if (storageKey === null) {
      const keys = [...this.known.keys()];
      this.known.clear();
      this.started = false;
      for (const key of keys) this.bump(key);
      return;
    }
    if (!storageKey.startsWith(DRAFT_KEY_PREFIX)) return;
    const key = storageKey.slice(DRAFT_KEY_PREFIX.length);
    this.known.set(key, parseEntry(raw));
    this.bump(key);
  }

  private entry(key: string): Entry | null {
    void this.versions.get(key);
    this.begin();
    if (!this.known.has(key)) this.known.set(key, parseEntry(this.storage?.getItem(draftKey(key)) ?? null));
    return this.known.get(key) ?? null;
  }

  private bump(key: string): void {
    this.versions.set(key, (this.versions.get(key) ?? 0) + 1);
  }

  private write(key: string, entry: Omit<Entry, 'touched'>): void {
    this.begin();
    this.known.delete(key);
    const keep = entry.text !== '' || entry.sent !== null;
    this.known.set(key, keep ? { ...entry, touched: this.now() } : null);
    this.save(key);
    this.bound();
    this.bump(key);
  }

  private bound(notify = true): void {
    const held = [...this.known].filter(([, entry]) => entry !== null).map(([key]) => key);
    for (const key of held.slice(0, Math.max(0, held.length - MAX_DRAFTS))) {
      this.known.set(key, null);
      this.storage?.removeItem(draftKey(key));
      if (notify) this.bump(key);
    }
  }

  private save(key: string): boolean {
    const entry = this.known.get(key) ?? null;
    try {
      if (entry === null) this.storage?.removeItem(draftKey(key));
      else this.storage?.setItem(draftKey(key), JSON.stringify({ ...entry, text: entry.text.slice(0, MAX_STORED_CHARS) }));
      return true;
    } catch {
      return false;
    }
  }

  private begin(): void {
    if (this.started) return;
    this.started = true;
    this.moveOver();
    const stored = this.storedKeys();
    const entries = stored.map((key): [string, Entry | null] => [key, parseEntry(this.storage?.getItem(draftKey(key)) ?? null)]);
    for (const [key, entry] of entries.filter((one) => one[1] !== null).sort((a, b) => a[1]!.touched - b[1]!.touched)) {
      if (!this.known.has(key)) this.known.set(key, entry);
    }
    this.bound(false);
  }

  private storedKeys(): string[] {
    const { storage } = this;
    if (!storage || typeof storage.key !== 'function' || typeof storage.length !== 'number') return [];
    const found: string[] = [];
    for (let at = 0; at < storage.length; at += 1) {
      const name = storage.key(at);
      if (name?.startsWith(DRAFT_KEY_PREFIX)) found.push(name.slice(DRAFT_KEY_PREFIX.length));
    }
    return found;
  }

  private moveOver(): void {
    let raw: string | null = null;
    try {
      raw = this.storage?.getItem(DRAFTS_KEY) ?? null;
    } catch {
      return;
    }
    if (raw === null) return;
    let allSaved = true;
    try {
      const parsed: unknown = JSON.parse(raw);
      for (const pair of Array.isArray(parsed) ? parsed.slice(-MAX_DRAFTS) : []) {
        if (!Array.isArray(pair) || typeof pair[0] !== 'string' || !isEntry(pair[1])) continue;
        if (this.storage?.getItem(draftKey(pair[0])) != null) continue;
        const entry: Entry = { text: pair[1].text, sent: pair[1].sent ?? null, touched: 0 };
        this.known.set(pair[0], entry);
        if (!this.save(pair[0])) allSaved = false;
      }
    } catch {
    }
    if (!allSaved) return;
    try {
      this.storage?.removeItem(DRAFTS_KEY);
    } catch {
    }
  }
}

function browserStorage(): Storage | null {
  try {
    return globalThis.localStorage ?? null;
  } catch {
    return null;
  }
}

export const drafts = new Drafts();

let signOuts = 0;

export function signOutCount(): number {
  return signOuts;
}

if (typeof globalThis.addEventListener === 'function') {
  globalThis.addEventListener('logged-out', () => {
    signOuts += 1;
    drafts.clear();
  });
  globalThis.addEventListener('storage', (event) => {
    const change = event as StorageEvent;
    if (change.storageArea === null || change.storageArea === globalThis.localStorage) drafts.adopt(change.key, change.newValue);
  });
}
