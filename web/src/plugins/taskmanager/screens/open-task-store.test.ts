import { describe, expect, test, vi } from 'vitest';
import { heldTask, loadWholeThread } from './open-task-store';

describe('the open task store before anything binds it', () => {
  test('answers empty and warns once', async () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    expect(heldTask(1)).toBeNull();
    await loadWholeThread(1);
    expect(warn).toHaveBeenCalledTimes(1);
    warn.mockRestore();
  });
});
