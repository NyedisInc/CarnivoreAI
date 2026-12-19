import type { SessionInfo } from '../../opscenter/api';
import { chatReadable } from '../../opscenter/cells/terminal-group/chat-facts';
import { isWidgetOffered } from '../../opscenter/lib/widget-offer';
import { sessionFaces, type SessionFace } from './registry.svelte';

export function drawable(row: SessionInfo): boolean {
  const family = row.agent_family ?? '';
  if (family === '' && !row.claude_session_uuid) return false;
  return chatReadable({
    hostKey: row.host_key || 'local',
    agentFamily: family,
    asleep: false,
    archived: false,
    closed: row.activity_status === 'dead',
  });
}

export function offeredFaces(row: SessionInfo | null): SessionFace[] {
  if (!row) return [];
  return sessionFaces().filter((face) => isWidgetOffered(face.widgetId) && drawable(row));
}
