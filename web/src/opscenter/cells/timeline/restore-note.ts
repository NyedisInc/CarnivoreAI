import { t } from '../../../lib/i18n/index.svelte';
import type { RestoreAnswer } from './api';

/* there is nothing */
export function databaseNote(answer: RestoreAnswer): string {
  if (answer.database === 'missing') return t('opscenter.cell.timeline.copy.db_missing');
  if (answer.database !== 'kept_existing') return '';
  const backup = answer.backup_rows;
  const existing = answer.database_rows;
  if (typeof backup === 'number' && typeof existing === 'number' && backup > existing) {
    return t('opscenter.cell.timeline.copy.db_kept_more', { backup, existing });
  }
  return t('opscenter.cell.timeline.copy.db_kept');
}
