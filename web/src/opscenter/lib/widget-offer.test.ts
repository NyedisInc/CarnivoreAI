/** @vitest-environment jsdom */
import { afterEach, describe, expect, test } from 'vitest';
import { cplugEnablement } from '../../plugins/host/enablement.svelte';
import { widgetMenuNodes } from '../cells/terminal-group/widget-tab-item';
import { isWidgetOffered, widgetFeatureOff } from './widget-offer';

const before = { ...cplugEnablement.enabled };
afterEach(() => {
  cplugEnablement.enabled = { ...before };
});

const leaves = (): string[] => widgetMenuNodes(new Set(), () => {}).flatMap((node) => node.children ?? []).map((leaf) => leaf.id);

describe('the session chat widget and its feature switch', () => {
  test('off or not yet answered: not offered by the lists, not in the + menu', () => {
    cplugEnablement.enabled = {};
    expect(widgetFeatureOff('core.sessionchat')).toBe(true);
    expect(isWidgetOffered('core.sessionchat')).toBe(false);
    expect(leaves()).not.toContain('widget/core.sessionchat');
    cplugEnablement.enabled = { sessionchat: false };
    expect(isWidgetOffered('core.sessionchat')).toBe(false);
    expect(leaves()).not.toContain('widget/core.sessionchat');
  });

  test('on: offered by the lists and by the + menu', () => {
    cplugEnablement.enabled = { sessionchat: true };
    expect(widgetFeatureOff('core.sessionchat')).toBe(false);
    expect(isWidgetOffered('core.sessionchat')).toBe(true);
    expect(leaves()).toContain('widget/core.sessionchat');
  });

  test('a widget no feature gates is unaffected', () => {
    cplugEnablement.enabled = {};
    expect(widgetFeatureOff('core.notes')).toBe(false);
    expect(isWidgetOffered('core.notes')).toBe(true);
  });
});
