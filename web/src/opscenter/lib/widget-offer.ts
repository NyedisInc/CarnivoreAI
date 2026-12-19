import { isWidgetDisabled } from '../../lib/item-settings/store.svelte';
import { cplugEnablement } from '../../plugins/host/enablement.svelte';

export const FEATURE_OF_WIDGET: Readonly<Record<string, string>> = { 'core.sessionchat': 'sessionchat' };

export function widgetFeatureOff(widgetId: string): boolean {
  const feature = FEATURE_OF_WIDGET[widgetId];
  return feature !== undefined && cplugEnablement.enabled[feature] !== true;
}

export function isWidgetOffered(widgetId: string): boolean {
  return !isWidgetDisabled(widgetId) && !widgetFeatureOff(widgetId);
}

export const isWidgetNotOffered = (widgetId: string): boolean => !isWidgetOffered(widgetId);
