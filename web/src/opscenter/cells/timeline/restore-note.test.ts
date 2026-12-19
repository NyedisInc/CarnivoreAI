import { describe, expect, it } from 'vitest';
import { t } from '../../../lib/i18n/index.svelte';
import type { RestoreAnswer } from './api';
import { databaseNote } from './restore-note';

const answer = (extra: Partial<RestoreAnswer>): RestoreAnswer => ({ transcript_status: 'written', session: { status: 'not_attempted', detail: '' }, ...extra });

describe('databaseNote', () => {
  it('says nothing for another family or a database that came back as it was', () => {
    expect(databaseNote(answer({}))).toBe('');
    expect(databaseNote(answer({ database: 'restored' }))).toBe('');
    expect(databaseNote(answer({ database: 'already_present' }))).toBe('');
  });

  it('says the backup has no database', () => {
    expect(databaseNote(answer({ database: 'missing' }))).toBe(t('opscenter.cell.timeline.copy.db_missing'));
    expect(databaseNote(answer({ database: 'missing' }))).not.toContain('opscenter.cell');
  });

  it('says the existing database was kept, and when the backup holds more says so and that another folder is not offered', () => {
    expect(databaseNote(answer({ database: 'kept_existing', database_rows: 20, backup_rows: 3 }))).toBe(t('opscenter.cell.timeline.copy.db_kept'));
    expect(databaseNote(answer({ database: 'kept_existing' }))).toBe(t('opscenter.cell.timeline.copy.db_kept'));
    const more = databaseNote(answer({ database: 'kept_existing', database_rows: 3, backup_rows: 50 }));
    expect(more).toContain('50 against 3');
    expect(more).toContain('another folder is not available');
  });
});
