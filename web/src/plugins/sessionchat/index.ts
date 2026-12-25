import manifest from '../../../../src/plugins/sessionchat/carnivore.toml';
import { lazyComponent, lazyFailed, lazyModule, registerSessionFace, registerSessionPanelSection, type CplugManifest, type CplugWeb } from '../sdk';
import { sessionChatCells } from './cells';
import { pressKey } from './api';

const PhoneChatFace = lazyComponent(() => import('./phone/PhoneChatFace.svelte'), 'sessionchat');
const PhoneLevelSwitch = lazyComponent(() => import('./phone/PhoneLevelSwitch.svelte'), 'sessionchat');
const PaneChatFace = lazyComponent(() => import('./pane/PaneChatFace.svelte'), 'sessionchat');
const PanelWaiting = lazyComponent(() => import('./PanelWaiting.svelte'), 'sessionchat');
const draftsFile = lazyModule(() => import('./drafts.svelte'), 'sessionchat');

export const sessionchatCplug: CplugWeb = {
  id: 'sessionchat',
  manifest: manifest as CplugManifest,
  cells: sessionChatCells,
  start: () => registerSessionPanelSection({ id: 'chat-waiting', component: PanelWaiting }),
};

registerSessionFace({ id: 'chat', widgetId: 'core.sessionchat', labelKey: 'cplug.sessionchat.phone.chat', component: PhoneChatFace, paneComponent: PaneChatFace, controls: PhoneLevelSwitch, pressKey,
  insertText: (sessionId, text) => void draftsFile.load().then(({ drafts }) => drafts.set(sessionId, drafts.get(sessionId) + text)).catch(lazyFailed) });
