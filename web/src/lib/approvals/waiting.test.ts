/** @vitest-environment jsdom */
import { afterEach, beforeEach, expect, test } from 'vitest';
import { approvals, questionPending } from './approvals.svelte';
import { cardContract, say } from './card-contract';
import type { ApprovalItem } from './approvals-model';
import { goToSoleWaiting } from './waiting';
import { approvalRows } from '../attention-kinds/rows';
import { pluginLinkOf } from '../plugins-page/plugin-settings-link';
import { SidebarWidgetRegistry } from '../sidebar-widgets/registry';
import { registerCoreSidebarWidgets } from '../sidebar-widgets/core-widgets';
import { closeFlyout, activeFlyout, openFlyout } from '../sidebar-widgets/flyout.svelte';
import { QUESTIONS_FLYOUT } from '../sidebar-widgets/widget-ids';
import { setLocale } from '../i18n/index.svelte';
import { installPluginApprovalDoors } from '../plugins-page/approval-flow-doors';

setLocale('en');
// What web/src/main.ts does at boot: a waiting plugin opens its step in place (#3452).
installPluginApprovalDoors();

const plugin = (id: string, reason = 'code_changed'): ApprovalItem => ({
  id: `plg:${id}`, source: 'waiting', host: 'local', session_id: '', kind: 'plugin_approval', title: id, reason, target: `#plugins/${id}/permissions`,
});
const dialog: ApprovalItem = { id: 'dlg:ses_1:ab', source: 'dialog', host: 'local', session_id: 'ses_1', kind: 'permission' };

beforeEach(() => {
  approvals.items = [];
  window.location.hash = '';
  closeFlyout();
});
afterEach(() => {
  approvals.items = [];
});

test('a waiting plugin lights the question light the same as a question does', () => {
  expect(questionPending()).toBe(false);
  approvals.items = [plugin('flow')];
  expect(questionPending()).toBe(true);
});

test('the question key with one waiting plugin and nothing else opens the list, with the item and its review button (#3452)', async () => {
  const registry = new SidebarWidgetRegistry();
  registerCoreSidebarWidgets(registry);
  approvals.items = [plugin('flow')];
  expect(openFlyout(QUESTIONS_FLYOUT, registry)).toBe(true);
  expect(activeFlyout()).toBe(QUESTIONS_FLYOUT);
  expect(window.location.hash).toBe('');
  expect(document.body.querySelector('[data-plugin-flow]'), 'no approval dialog by itself').toBeNull();
});

test('the sidebar row door: one waiting item that is not a plugin goes straight to its place', () => {
  approvals.items = [{ ...plugin('beast'), target: '#settings/features/beast' }];
  expect(goToSoleWaiting()).toBe(true);
  expect(window.location.hash).toBe('#settings/features/beast');
  expect(document.body.querySelector('[data-plugin-flow]')).toBeNull();
});

test('several waiting items open the list instead', () => {
  const registry = new SidebarWidgetRegistry();
  registerCoreSidebarWidgets(registry);
  approvals.items = [plugin('flow'), plugin('beast', 'grant_waiting')];
  expect(openFlyout(QUESTIONS_FLYOUT, registry)).toBe(true);
  expect(window.location.hash).toBe('');
  expect(activeFlyout()).toBe(QUESTIONS_FLYOUT);
});

test('a lone question keeps opening the list, and a waiting item beside it counts as several', () => {
  approvals.items = [dialog];
  expect(goToSoleWaiting()).toBe(false);
  approvals.items = [dialog, plugin('flow')];
  expect(goToSoleWaiting()).toBe(false);
  expect(window.location.hash).toBe('');
});

test('a waiting item with no fragment for a place is never followed', () => {
  approvals.items = [{ ...plugin('flow'), target: 'https://elsewhere.example/' }];
  expect(goToSoleWaiting()).toBe(false);
});

test('the plugin review link opens the plugins page on that plugin permissions tab', () => {
  expect(pluginLinkOf('#plugins/flow/permissions')).toEqual({ cplugId: 'flow', settings: false, review: true });
  expect(pluginLinkOf('#plugins/flow/settings')).toEqual({ cplugId: 'flow', settings: true, review: false });
  expect(pluginLinkOf('#plugins/flow')).toEqual({ cplugId: 'flow', settings: false, review: false });
});

test('the card says who waits and why in the catalog words, whatever the kind', () => {
  const card = cardContract(plugin('flow'));
  expect(card.kind).toBe('waiting');
  expect(card.who).toBe('flow');
  expect(say(card.headline)).toBe('flow is waiting for your approval');
  expect(card.facts.map((f) => say({ text: f.value.map(say).join(', ') }))).toEqual(['its code changed since you approved it']);
  const unknown = cardContract({ ...plugin('x'), kind: 'future_kind', reason: 'some_new_reason' });
  expect(unknown.facts[0]!.value.map(say).join()).toBe('some_new_reason');
});

test('the bell and widgets row a waiting item with a link target', () => {
  const [row] = approvalRows([plugin('flow')]);
  expect(row!.target).toEqual({ source: 'link', href: '#plugins/flow/permissions' });
  expect(row!.what).toBe('flow');
});
