
export const STATUS_HOST = Symbol('task-manager-status-host');

export interface StatusHost {
  close: () => void;
}
