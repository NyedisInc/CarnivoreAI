import { describe, expect, test } from 'vitest';
import { PRIMARY_SLOT } from '../engine/model';
import type { Layout } from '../engine/types';
import { displayedTabs, freeName, fromServerShape, nameProblem, toServerShape, visibleTerminals } from './shape';

/** A grid of one flex row holding these slots. */
function grid(...ids: string[]): Layout {
  return {
    v: 6,
    rows: [{ id: 'r1', kind: 'flex', size: 1, slots: ids.map((id) => ({ id: id as never, fr: 1 / ids.length })) }],
    hidden: [],
    heroCollapsed: false,
    collapsed: [],
  };
}

describe('toServerShape', () => {
  test('the pane becomes the anchor row slot, every component gets an explicit group, the grid is kept', () => {
    const layout = grid(PRIMARY_SLOT, 'terminal:row:2', 'notes');
    const out = toServerShape(layout, { [PRIMARY_SLOT]: { tabs: [PRIMARY_SLOT, 'terminal:row:3'] } }, 1);
    expect(out.groups).toEqual({
      [PRIMARY_SLOT]: { tabs: ['terminal:row:1', 'terminal:row:3'] },
      'terminal:row:2': { tabs: ['terminal:row:2'] },
    });
    expect(out.layout).toEqual(layout);
    expect(out.layout).not.toBe(layout);
  });
});

describe('fromServerShape', () => {
  test('an anchor already in the pane component comes back as the pane', () => {
    const shape = toServerShape(grid(PRIMARY_SLOT, 'terminal:row:2'), {}, 1);
    const drawn = fromServerShape(shape, 1)!;
    expect(drawn.groups[PRIMARY_SLOT]).toEqual({ tabs: [PRIMARY_SLOT] });
    expect(drawn.layout).toEqual(grid(PRIMARY_SLOT, 'terminal:row:2'));
  });

  test('an anchor in another component moves the pane key there, and the old pane component keeps a free key', () => {
    const shape = {
      layout: grid(PRIMARY_SLOT, 'terminal:row:2'),
      groups: { [PRIMARY_SLOT]: { tabs: ['terminal:row:1'] }, 'terminal:row:2': { tabs: ['terminal:row:2', 'terminal:row:3'] } },
    };
    const drawn = fromServerShape(shape, 3)!;
    const ids = drawn.layout!.rows[0]!.slots.map((slot) => slot.id);
    expect(ids).toEqual(['terminal:row:1', PRIMARY_SLOT]);
    expect(drawn.groups).toEqual({
      'terminal:row:1': { tabs: ['terminal:row:1'] },
      [PRIMARY_SLOT]: { tabs: ['terminal:row:2', PRIMARY_SLOT] },
    });
  });

  test('a shape with no grid becomes one row of its components', () => {
    const drawn = fromServerShape({ layout: null, groups: { 'terminal:row:1': { tabs: ['terminal:row:1', 'terminal:row:2'] } } }, 2)!;
    expect(drawn.layout!.rows[0]!.slots.map((slot) => slot.id)).toEqual([PRIMARY_SLOT]);
    expect(drawn.groups[PRIMARY_SLOT]!.tabs).toEqual(['terminal:row:1', PRIMARY_SLOT]);
  });

  test('an anchor the shape does not display answers null', () => {
    expect(fromServerShape({ layout: grid('terminal:row:1', 'terminal:row:2'), groups: {} }, 9)).toBeNull();
  });

  test('round trip: what is drawn from a shape is written back as the same shape', () => {
    const shape = {
      layout: grid('terminal:row:4', 'terminal:row:2'),
      groups: { 'terminal:row:4': { tabs: ['terminal:row:4', 'terminal:row:1'] }, 'terminal:row:2': { tabs: ['terminal:row:2'] } },
    };
    const drawn = fromServerShape(shape, 1)!;
    const back = toServerShape(drawn.layout!, drawn.groups, 1);
    expect(displayedTabs(back.layout!, back.groups)).toEqual(['terminal:row:4', 'terminal:row:1', 'terminal:row:2']);
    expect(visibleTerminals(back.layout!)).toBe(2);
  });

  test('unresolved terminal:peer component keys are re-keyed so persist.validate keeps the full grid (#3411)', async () => {
    const { validate } = await import('../engine/persist');
    const { META } = await import('../engine/meta');
    const staleA = 'terminal:peer:7a1c0e52-3b94-4d6f-9a28-5e0d4c7b1f36/9b3e6a41-c2d7-4e58-8f10-2a6c5d9e7b03';
    const staleB = 'terminal:peer:7a1c0e52-3b94-4d6f-9a28-5e0d4c7b1f36/c05d8f72-1e46-4b93-a7d2-6f3b9e1a4c58';
    const shape = {
      layout: {
        v: 6 as const,
        rows: [
          { id: 'r1' as const, kind: 'flex' as const, size: 0.5, slots: [{ id: PRIMARY_SLOT, fr: 0.5 }, { id: staleA as never, fr: 0.5, span: 2 }] },
          { id: 'r2' as const, kind: 'flex' as const, size: 0.5, slots: [{ id: staleB as never, fr: 1 }], reserved: [{ of: staleA as never, at: 1 }] },
        ],
        hidden: [],
        heroCollapsed: false,
        collapsed: [],
      },
      groups: {
        [PRIMARY_SLOT]: { tabs: ['terminal:row:6', 'terminal:row:332'] },
        [staleA]: { tabs: ['terminal:row:319', 'terminal:row:5'] },
        [staleB]: { tabs: [staleB] },
      },
    };
    const drawn = fromServerShape(shape, 6)!;
    expect(Object.keys(drawn.groups).some((k) => k.startsWith('terminal:peer:'))).toBe(false);
    expect(drawn.groups['terminal:row:319']?.tabs).toEqual(['terminal:row:319', 'terminal:row:5']);
    expect(drawn.groups['terminal:c1']).toBeDefined();
    expect(drawn.layout!.rows[1]!.reserved).toEqual([{ of: 'terminal:row:319', at: 1 }]);
    const checked = validate(drawn.layout, META, 'terminal', '');
    expect(checked.refusal).toBeNull();
    expect(checked.layout!.rows).toHaveLength(2);
  });

  test('a stale component key colliding with the anchor or another group tab is re-keyed onto one of its own tabs (#3593)', () => {
    const shape = {
      layout: grid(PRIMARY_SLOT, 'terminal:row:123', 'terminal:row:120'),
      groups: {
        [PRIMARY_SLOT]: { tabs: ['terminal:row:120', 'terminal:row:589'] },
        'terminal:row:123': { tabs: ['terminal:row:123', 'terminal:row:647'] },
        'terminal:row:120': { tabs: ['terminal:row:557', 'terminal:row:193', 'terminal:row:657'] },
      },
    };
    const drawn = fromServerShape(shape, 120)!;
    const ids = drawn.layout!.rows[0]!.slots.map((slot) => slot.id);
    expect(ids).toEqual([PRIMARY_SLOT, 'terminal:row:123', 'terminal:row:557']);
    expect(drawn.groups[PRIMARY_SLOT]?.tabs).toEqual([PRIMARY_SLOT, 'terminal:row:589']);
    expect(drawn.groups['terminal:row:557']?.tabs).toEqual(['terminal:row:557', 'terminal:row:193', 'terminal:row:657']);
    expect(drawn.groups['terminal:row:120']).toBeUndefined();
  });
});

describe('names', () => {
  test('the server rule, checked first', () => {
    expect(nameProblem('   ')).toBe('empty');
    expect(nameProblem('x'.repeat(61))).toBe('too_long');
    expect(nameProblem('a\u0007b')).toBe('invalid');
    expect(nameProblem('  api + web  ')).toBeNull();
  });

  test('a taken suggestion is numbered, ignoring case', () => {
    const numbered = (name: string, n: number) => `${name} ${n}`;
    expect(freeName('api + web', [], numbered)).toBe('api + web');
    expect(freeName('api + web', ['API + WEB', 'api + web 2'], numbered)).toBe('api + web 3');
  });
});
