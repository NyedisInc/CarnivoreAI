import manifest from '../../../../src/plugins/sessionchat/carnivore.toml';
import type { CplugManifest, CplugPopout } from '../sdk';
import { sessionChatCells } from './cells';

export const sessionchatPopout: CplugPopout = { id: 'sessionchat', manifest: manifest as CplugManifest, tabs: [], cells: sessionChatCells };
