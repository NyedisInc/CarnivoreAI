import { t } from '../sdk';

export function clock(seconds: number): string {
  return new Date(seconds * 1000).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });
}

export function waitingSince(seconds: number, now: number = Date.now()): string {
  const then = new Date(seconds * 1000);
  const sameDay = then.toDateString() === new Date(now).toDateString();
  const day = sameDay ? '' : `${then.toLocaleDateString(undefined, { month: 'short', day: 'numeric' })}, `;
  return `${day}${then.toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' })}`.toLowerCase();
}

export function stepTime(seconds: number | null): string {
  if (seconds === null) return '';
  if (seconds < 10) return t('cplug.sessionchat.work.time_s', { s: String(Math.round(seconds * 10) / 10) });
  const whole = Math.round(seconds);
  if (whole < 60) return t('cplug.sessionchat.work.time_s', { s: whole });
  return t('cplug.sessionchat.work.time_m', { m: Math.floor(whole / 60), s: whole % 60 });
}

export function toolLabel(name: string): string {
  const found = /^mcp__([^_](?:[^_]|_(?!_))*)__(.+)$/.exec(name);
  return found ? `${found[1]!.replace(/_/g, ' ')}: ${found[2]!.replace(/_/g, ' ')}` : name;
}
