
export interface PluginToast {
  id?: string;
  session_id?: string;
  kind?: string;
  notify_type?: string;
}

export type ToastOpener = (toast: PluginToast) => Promise<boolean>;

const openers: ToastOpener[] = [];

export function registerToastOpener(opener: ToastOpener): () => void {
  if (!openers.includes(opener)) openers.push(opener);
  if (typeof window !== 'undefined' && window.CloudeWeb) Object.assign(window.CloudeWeb, { openPluginToast });
  return () => {
    const at = openers.indexOf(opener);
    if (at >= 0) openers.splice(at, 1);
  };
}

export async function openPluginToast(toast: PluginToast): Promise<boolean> {
  for (const opener of openers) {
    try {
      if (await opener(toast)) return true;
    } catch (err) {
      console.warn('[toast-openers] opener failed', err instanceof Error ? err.message : err);
    }
  }
  return false;
}
