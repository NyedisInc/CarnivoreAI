import { expect, test } from 'vitest';
import { ownTerminalTab } from './tab-terminal';

const NOTES = 'widget:core.notes';

test('a terminal tab that shows is the one', () => {
  expect(ownTerminalTab(['terminal:row:7', NOTES], 'terminal:row:7', null)).toBe('terminal:row:7');
});

test('while a widget tab shows, the terminal that showed last is the one', () => {
  expect(ownTerminalTab(['terminal:row:7', 'terminal:row:8', NOTES], NOTES, 'terminal:row:8')).toBe('terminal:row:8');
});

test('a last-shown terminal that has left the strip is not kept; the first terminal of the strip stands in', () => {
  expect(ownTerminalTab(['terminal:row:7', NOTES], NOTES, 'terminal:row:9')).toBe('terminal:row:7');
});

test('a strip with no terminal has none, never another component\'s', () => {
  expect(ownTerminalTab([NOTES], NOTES, null)).toBeNull();
  expect(ownTerminalTab([NOTES], NOTES, 'terminal:row:7')).toBeNull();
});
