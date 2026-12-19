import manifest from '../../../../src/plugins/sessionchat/carnivore.toml';
import { registerSessionFace, registerSessionPanelSection, type CplugManifest, type CplugWeb } from '../sdk';
import PhoneChatFace from './phone/PhoneChatFace.svelte';
import PhoneLevelSwitch from './phone/PhoneLevelSwitch.svelte';
import PaneChatFace from './pane/PaneChatFace.svelte';
import { sessionChatCells } from './cells';
import { pressKey } from './api';
import { drafts } from './drafts.svelte';
import PanelWaiting from './PanelWaiting.svelte';

export const sessionchatCplug: CplugWeb = {
  id: 'sessionchat',
  manifest: manifest as CplugManifest,
  cells: sessionChatCells,
};

registerSessionFace({ id: 'chat', widgetId: 'core.sessionchat', labelKey: 'cplug.sessionchat.phone.chat', component: PhoneChatFace, paneComponent: PaneChatFace, controls: PhoneLevelSwitch, pressKey,
  insertText: (sessionId, text) => drafts.set(sessionId, drafts.get(sessionId) + text) });

registerSessionPanelSection({ id: 'chat-waiting', component: PanelWaiting });
