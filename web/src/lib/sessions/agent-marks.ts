import type { SessionInfo } from '../../opscenter/api/types';
import { t } from '../i18n/index.svelte';
import { hostOffline, loginExpiredLabel, usageLimitLabel } from '../led';
import { stuckLabel } from '../stuck/stuck-label';
import { hostWindow } from './env';
import { isFoldedGhost } from './ghost-row';

export interface AgentMarkFacts {
  /* could not be determined */
  family: string | null;
  status: string | null;
  unread: boolean;
  startupGate: string | null;
  statusSource: string | null;
  activityHint: string | null;
  usageLimit?: string | null;
  loginExpired?: string | null;
  stuck?: string | null;
  stuckSession?: string | null;
  parkedSummary?: string | null;
  hostOffline?: string | null;
  icon?: string | null;
  transport: string | null;
  agentManaged?: boolean;
}

export const NOT_MEASURED: Readonly<AgentMarkFacts> = Object.freeze({
  family: null,
  status: null,
  unread: false,
  startupGate: null,
  statusSource: null,
  activityHint: null,
  usageLimit: null,
  loginExpired: null,
  stuck: null,
  stuckSession: null,
  parkedSummary: null,
  hostOffline: null,
  transport: null,
});

export interface ProviderMark {
  key: string;
  svg: string;
  label: string;
}

interface LegacyMarks {
  AgentFamilyIcon?: {
    svg(family: string | null, size?: number): string;
    normalize(family: string | null): string;
    labelFor(family: string | null): string;
  };
  SessionTransport?: { stateFor(name: string): string | undefined };
  WrapperMark?: {
    svg(wrapper: { icon: string | null; family: string | null }, size?: number): string;
    source(wrapper: { icon: string | null; family: string | null }): 'icon' | 'family';
  };
}

const legacy = (): LegacyMarks => (hostWindow() ?? {}) as unknown as LegacyMarks;

export function transportFor(tmuxName: string | null): string | null {
  const mod = legacy().SessionTransport;
  if (!tmuxName || !mod || typeof mod.stateFor !== 'function') return null;
  return mod.stateFor(tmuxName) ?? null;
}

export interface FaceRow {
  agent_family?: string | null;
  agent_wrapper_icon?: string | null;
  activity_status?: string | null;
  status?: string | null;
  unread?: boolean | null;
  startup_gate?: string | null;
  status_source?: string | null;
  activity_hint?: string | null;
  parked_summary?: string | null;
  usage_limit?: unknown;
  login_expired?: unknown;
  stuck?: unknown;
  session_id?: string | null;
  session?: { id?: string | null } | null;
  host_key?: string | null;
  host_label?: string | null;
  host_state?: string | null;
  tmux_session?: string | null;
  name?: string | null;
  agent_managed?: boolean | null;
  notifications_muted?: boolean | null;
}

export interface FaceOptions {
  lifecycle?: 'stopped' | 'asleep';
  transport?: string | null;
}

export function faceFacts(row: FaceRow, opts: FaceOptions = {}): AgentMarkFacts {
  const family = row.agent_family ?? null;
  const ghost = isFoldedGhost(row);
  if (opts.lifecycle) {
    return {
      ...NOT_MEASURED,
      family,
      icon: row.agent_wrapper_icon ?? null,
      status: opts.lifecycle,
      unread: !ghost && opts.lifecycle === 'asleep' && row.unread === true,
      transport: opts.transport ?? null,
      agentManaged: ghost,
    };
  }
  return {
    family,
    icon: row.agent_wrapper_icon ?? null,
    status: ghost && (row.activity_status ?? row.status) === 'finished_unread' ? 'idle' : (row.activity_status ?? row.status ?? null),
    unread: !ghost && row.unread === true,
    startupGate: row.startup_gate ?? null,
    statusSource: row.status_source ?? null,
    activityHint: row.activity_hint ?? null,
    parkedSummary: row.parked_summary ?? null,
    usageLimit: usageLimitLabel(row),
    loginExpired: loginExpiredLabel(row),
    stuck: stuckLabel(row),
    stuckSession: row.session_id ?? row.session?.id ?? null,
    hostOffline: hostOffline(row),
    transport: opts.transport !== undefined ? opts.transport : transportFor(row.tmux_session ?? row.name ?? null),
    agentManaged: ghost,
  };
}

export function agentMarkFacts(row: SessionInfo): AgentMarkFacts {
  return faceFacts(row);
}

export function providerMark(family: string | null, size = 14): ProviderMark {
  const lower = typeof family === 'string' ? family.toLowerCase() : '';
  if (lower === 'antigravity' || lower === 'agy') {
    const mod = legacy().WrapperMark;
    const svg = mod ? mod.svg({ icon: 'logo-antigravity', family: 'custom' }, size) : '';
    const text = t('ledger.editor.provider_antigravity');
    const label = text && text !== 'ledger.editor.provider_antigravity' ? text : 'antigravity';
    return { key: 'antigravity', svg, label };
  }
  const icon = legacy().AgentFamilyIcon;
  const key = icon ? icon.normalize(family) : 'unknown';
  const catalogKey = `session.agentfamily.${key}`;
  const text = t(catalogKey);
  const label = text && text !== catalogKey ? text : (icon ? icon.labelFor(key) : key);
  return { key, svg: icon ? icon.svg(family, size) : '', label };
}

export interface WrapperMarkView extends ProviderMark {
  source: 'icon' | 'family';
}

export function wrapperMark(icon: string | null, family: string | null, size = 14): WrapperMarkView {
  const base = providerMark(family, size);
  const mod = legacy().WrapperMark;
  if (!mod) return { ...base, source: 'family' };
  const facts = { icon: icon ?? null, family };
  return { ...base, svg: mod.svg(facts, size), source: mod.source(facts) };
}

export const SHELL_STATUS_SOURCE = 'shell';

export function showsStatusLight(family: string | null | undefined, statusSource?: string | null): boolean {
  return family !== 'shell' && family !== 'browser' && statusSource !== SHELL_STATUS_SOURCE;
}

export function sessionMark(family: string | null, icon: string | null | undefined, size = 14): ProviderMark {
  const base = providerMark(family, size);
  return family === 'custom' && icon ? { ...base, svg: wrapperMark(icon, family, size).svg } : base;
}

export const LAUNCH_MARK_PX = 24;
export const LAUNCH_MARK_PX_COMPACT = 20;
