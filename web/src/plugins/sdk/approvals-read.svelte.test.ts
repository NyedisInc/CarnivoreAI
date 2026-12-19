import { afterEach, describe, expect, test } from 'vitest';
import * as sdk from './index';
import { approvals } from '../../lib/approvals/approvals.svelte';
import type { ApprovalItem } from '../../lib/approvals/approvals-model';

const ITEM = { id: 'd1', source: 'dialog', host: 'local', session_id: 'ses_1', kind: 'permission', question: 'Proceed?' } as ApprovalItem;

afterEach(() => { approvals.items = []; approvals.notices = {}; });

describe('waitingItems', () => {
  test('reads the inbox', () => {
    approvals.items = [ITEM];
    expect(sdk.waitingItems().map((item) => item.id)).toEqual(['d1']);
  });

  test('editing, pushing to or clearing what it returns leaves core\'s inbox untouched', () => {
    approvals.items = [ITEM];
    const got = sdk.waitingItems() as ApprovalItem[];
    got[0]!.question = 'changed';
    got.push({ ...ITEM, id: 'd2' });
    got.length = 0;
    expect(approvals.items).toHaveLength(1);
    expect(approvals.items[0]!.question).toBe('Proceed?');
  });

  test('the sdk no longer exports the writable store', () => {
    expect('approvals' in sdk).toBe(false);
    expect('noticeKey' in sdk).toBe(false);
  });
});
