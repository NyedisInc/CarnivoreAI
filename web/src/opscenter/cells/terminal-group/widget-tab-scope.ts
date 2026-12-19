import { sessions } from '../../api';
import { activeTerminalSessionId } from '../../lib/active-terminal';
import { tabScopeFor, type SessionScope } from '../../widgets/session-scope';

export function widgetTabScope(sessionBased: boolean, terminalTab: string | null): SessionScope | undefined {
  if (!sessionBased || terminalTab === null) return undefined;
  return tabScopeFor(sessions.data, activeTerminalSessionId(terminalTab));
}
