import { auth } from '../opscenter/api/auth.svelte';
import { seedSwarmSwitch } from '../lib/swarm-switch/control.svelte';
import { cplugEnablement } from '../plugins/host/enablement.svelte';

auth.state = 'signed-out';
auth.notice = '';

seedSwarmSwitch({ enabled: true });
Object.assign(cplugEnablement.enabled, { taskmanager: true, share: true, messaging: true });
