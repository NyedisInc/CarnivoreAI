// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { beginHoldForOpeningClick, arrivalHoldActive, endArrivalHold } from './arrival-hold';
import { handOpenRowToPane } from './open-row-focus';
import { activateRow as shellActivate } from '../sidebar-shell/row-activate';
import { activateRow as legacyActivate } from '../drawer/row-switch';
import { terminalLayout } from '../../opscenter/engine/layout.svelte';
import { PRIMARY_SLOT } from '../../opscenter/engine/model';
import { activeTabFor, resetTabCache, setGroups } from '../../opscenter/engine/tab-groups.svelte';
import { inputFocus } from '../../opscenter/lib/input-focus.svelte';

const g = globalThis as Record<string, unknown>;
let row: HTMLElement;
let focusTerminal: ReturnType<typeof vi.fn>;
let ctrl: Record<string, unknown>;

beforeEach(() => {
  document.body.innerHTML = '<div id="session-sidebar-list"><div class="session-sidebar-row" tabindex="0" data-name="cloude_a" data-session-id="ses_a" data-active="1"><input id="ed"></div></div>';
  row = document.querySelector('.session-sidebar-row') as HTMLElement;
  focusTerminal = vi.fn();
  g.App = { currentScreen: 'terminal', focusTerminal, returnToExistingTerminal: vi.fn() };
  g.NavigationGeneration = { claim: () => {}, begin: vi.fn(), current: () => 1, isCurrent: () => true, keep: () => true };
  g.API = { setSessionUnread: vi.fn(async () => ({})), getSession: vi.fn(async () => null), adoptSession: vi.fn() };
  ctrl = { _activeTmuxName: 'cloude_a', _pendingSelection: null, _closeAfterSwitch: vi.fn(), rows: () => [] };
});
afterEach(() => {
  endArrivalHold();
  Object.defineProperty(window, 'innerWidth', { value: 1024, configurable: true });
  terminalLayout.restore(terminalLayout.snapshot());
  resetTabCache();
  localStorage.clear();
  delete g.TerminalController;
  for (const k of ['App', 'NavigationGeneration', 'API']) delete g[k];
});

describe('a click on the open row', () => {
  it('starts the hold even though the row is painted open', () => {
    beginHoldForOpeningClick(row);
    expect(arrivalHoldActive()).toBe(true);
  });

  it('shell: hands the keyboard to the pane through the one door, by the ids the row carries', async () => {
    await shellActivate(ctrl as never, row, true);
    expect(focusTerminal).toHaveBeenCalledExactlyOnceWith(['ses_a', 'cloude_a']);
  });

  it('legacy drawer: the same hand-off', async () => {
    await legacyActivate(ctrl as never, row, { gesture: true, viaClick: true });
    expect(focusTerminal).toHaveBeenCalledExactlyOnceWith(['ses_a', 'cloude_a']);
  });

  it('Enter (not a click) leaves the keyboard on the row, in both trees', async () => {
    await shellActivate(ctrl as never, row);
    await legacyActivate(ctrl as never, row, { gesture: true });
    expect(focusTerminal).not.toHaveBeenCalled();
  });

  it('a click while a text field has focus does not take the keyboard, and frees the row keys', () => {
    beginHoldForOpeningClick(row);
    (document.getElementById('ed') as HTMLElement).focus();
    handOpenRowToPane(row);
    expect(focusTerminal).not.toHaveBeenCalled();
    expect(arrivalHoldActive()).toBe(false);
  });

  it('a row painted open while another switch is pending really opens, and the click still holds', async () => {
    ctrl._pendingSelection = { name: 'cloude_b', nav: null };
    beginHoldForOpeningClick(row);
    await shellActivate(ctrl as never, row, true);
    expect(arrivalHoldActive()).toBe(true);
    expect((g.API as { getSession: unknown }).getSession).toHaveBeenCalled();
    expect(focusTerminal).not.toHaveBeenCalled();
  });
});

describe('the open session behind another tab of its strip (#3515)', () => {
  const BEHIND = 'terminal:row:8';
  beforeEach(() => {
    g.TerminalController = { _sessionId: () => 'ses_a' };
    setGroups(terminalLayout, { [PRIMARY_SLOT]: { tabs: [PRIMARY_SLOT, BEHIND] } });
    terminalLayout.restore(terminalLayout.snapshot());
  });

  it('a click on its row brings its tab forward, claims the keyboard for it and hands the arrival on', async () => {
    const { selectTab } = await import('../../opscenter/engine/tab-groups.svelte');
    selectTab(terminalLayout, PRIMARY_SLOT, BEHIND);
    expect(activeTabFor(terminalLayout, PRIMARY_SLOT)).toBe(BEHIND);
    await shellActivate(ctrl as never, row, true);
    expect(activeTabFor(terminalLayout, PRIMARY_SLOT)).toBe(PRIMARY_SLOT);
    expect(inputFocus.owner).toBe(PRIMARY_SLOT);
    expect(focusTerminal).toHaveBeenCalledExactlyOnceWith(['ses_a', 'cloude_a']);
  });

  it('Enter on the row leaves the tab where it is', async () => {
    const { selectTab } = await import('../../opscenter/engine/tab-groups.svelte');
    selectTab(terminalLayout, PRIMARY_SLOT, BEHIND);
    await shellActivate(ctrl as never, row);
    expect(activeTabFor(terminalLayout, PRIMARY_SLOT)).toBe(BEHIND);
  });
});

describe('on a phone', () => {
  it('tapping the open row closes the drawer and focuses nothing, and frees the row keys', async () => {
    Object.defineProperty(window, 'innerWidth', { value: 400, configurable: true });
    beginHoldForOpeningClick(row);
    await shellActivate(ctrl as never, row, true);
    expect(focusTerminal).not.toHaveBeenCalled();
    expect(ctrl._closeAfterSwitch).toHaveBeenCalled();
    expect(arrivalHoldActive()).toBe(false);
  });
});

describe('a member row of a saved split (#3515)', () => {
  let openLayout: ReturnType<typeof vi.fn>;
  let member: HTMLElement;
  beforeEach(() => {
    openLayout = vi.fn(async () => undefined);
    g.CloudeWeb = { layoutPage: { openLayout } };
    member = document.createElement('div');
    member.className = 'session-sidebar-row';
    member.setAttribute('data-name', 'cloude_b');
    member.setAttribute('data-band', 'layout:L1');
    member.setAttribute('data-session-uuid', 'u2');
    document.body.append(member);
  });
  afterEach(() => { delete g.CloudeWeb; });

  it('a click asks the page for the member and its keyboard', async () => {
    await shellActivate(ctrl as never, member, true);
    expect(openLayout).toHaveBeenCalledExactlyOnceWith('L1', 'u2', true);
  });

  it('Enter opens it the same way but leaves the keyboard on the row', async () => {
    await shellActivate(ctrl as never, member);
    expect(openLayout).toHaveBeenCalledExactlyOnceWith('L1', 'u2', false);
  });

  it('a tap on a phone asks for no keyboard and frees the row keys', async () => {
    Object.defineProperty(window, 'innerWidth', { value: 400, configurable: true });
    beginHoldForOpeningClick(member);
    await shellActivate(ctrl as never, member, true);
    expect(openLayout).toHaveBeenCalledExactlyOnceWith('L1', 'u2', false);
    expect(arrivalHoldActive()).toBe(false);
  });
});
