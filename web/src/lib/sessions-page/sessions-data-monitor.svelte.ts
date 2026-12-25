import { authFetch } from '../../opscenter/api/auth.svelte';
import { subscribe } from '../../opscenter/api/events.svelte';
import { resourcePush } from '../resource-push/boot';
import { PROJECT_LIST_TOPICS } from '../resource-push/projects-topics';
import type { DataAnswer } from './data-model';

const POLL_MS = 30000;
export const DATA_TOPICS: string[] = [...PROJECT_LIST_TOPICS];

export function registerSessionDataTopic(topic: string): void {
    if (topic && !DATA_TOPICS.includes(topic)) DATA_TOPICS.push(topic);
}

export type DataReader = () => Promise<DataAnswer>;

export const readData: DataReader = () => authFetch<DataAnswer>('/sessions/data');

export class DataMonitor {
    answer = $state<DataAnswer | null>(null);
    status = $state<'loading' | 'ready' | 'error'>('loading');
    failed = $state(false);

    readonly #read: DataReader;
    #ticket = 0;
    #stops: Array<() => void> = [];

    constructor(read: DataReader = readData) {
        this.#read = read;
    }

    start(): void {
        this.stop();
        void this.refresh();
        this.#stops.push(
            resourcePush().pushOrPoll(() => void this.refresh(), POLL_MS, DATA_TOPICS),
            subscribe('sessions.changed', () => void this.refresh()),
        );
    }

    stop(): void {
        this.#ticket += 1;
        for (const off of this.#stops.splice(0)) off();
    }

    async refresh(): Promise<void> {
        const mine = ++this.#ticket;
        try {
            const answer = await this.#read();
            if (mine !== this.#ticket) return;
            this.answer = answer;
            this.failed = false;
            this.status = 'ready';
        } catch (error) {
            if (mine !== this.#ticket) return;
            console.warn('CloudeOpscenter: the session data could not be read', error);
            this.failed = true;
            if (this.answer === null) this.status = 'error';
        }
    }
}
