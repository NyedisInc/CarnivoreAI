import manifest from '../../../../src/plugins/reviewboard/carnivore.toml';
import type { CplugManifest, CplugPopout } from '../sdk';
import { reviewboardTab } from './board-tab';
import { registerBoardKeys } from './public/board-keys';
import { reviewWidget } from './review-widget';

export const reviewboardPopout: CplugPopout = { id: 'reviewboard', manifest: manifest as CplugManifest, tabs: [reviewboardTab], widgets: [reviewWidget], start: registerBoardKeys };
