import { afterEach, describe, expect, test } from 'vitest';
import { registerSessionPanelSection, resetSessionPanelSections, sessionPanelSections } from './registry.svelte';

const part = (id: string) => ({ id, component: (() => {}) as never });

afterEach(() => resetSessionPanelSections());

describe('session panel sections', () => {
  test('keeps registration order and replaces a section registered twice', () => {
    registerSessionPanelSection(part('a'));
    registerSessionPanelSection(part('b'));
    registerSessionPanelSection(part('a'));
    expect(sessionPanelSections().map((s) => s.id)).toEqual(['b', 'a']);
  });
});
