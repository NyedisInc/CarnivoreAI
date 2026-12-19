import { legacyGlobal } from '../legacy-globals';
import { hostWindow } from '../sessions/env';
import { mountInto } from '../mount';
import { PRIMARY_SLOT } from '../../opscenter/engine/model';
import { phoneTabSource } from '../../opscenter/layouts/phone.svelte';
import { overlayClient } from '../../opscenter/phone/overlay-client.svelte';
import PhoneMic from './PhoneMic.svelte';
import { createMic, type MicDeps } from './controller.svelte';
import { nativeStarter, recordStarter, speechStarter, transcribeReady } from './engines';

export function activeMicTerminal(): unknown {
    const active = phoneTabSource.active();
    if (active !== PRIMARY_SLOT && overlayClient.slot === active && overlayClient.client) {
        return overlayClient.client;
    }
    return legacyGlobal('TerminalController');
}

function realDeps(): MicDeps {
    const native = nativeStarter();
    return {
        claim: () => legacyGlobal<{ claim(what: string): unknown }>('TerminalInputOwnership')?.claim('mic') ?? null,
        deliver: (text, ticket) => legacyGlobal<{ injectText(term: unknown, text: string, ticket: unknown): void }>('ClipboardTools')
            ?.injectText(activeMicTerminal(), text, ticket),
        speech: native ?? speechStarter(),
        speechNeedsHttps: !native,
        record: recordStarter(),
        transcribeReady,
    };
}

export function bootPhoneMic(): void {
    let mic: ReturnType<typeof createMic> | null = null;
    Object.assign(hostWindow() ?? {}, { PhoneMic: {
        start() {
            if (!mic) {
                const host = document.createElement('div');
                host.id = 'phone-mic-host';
                document.body.appendChild(host);
                mic = createMic(realDeps());
                mountInto(host, PhoneMic, { mic });
            }
            mic.start();
        },
    } });
}
