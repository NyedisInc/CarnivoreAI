
<script lang="ts">
  import StatusLed from '../StatusLed.svelte';
  import StuckMark from '../stuck/StuckMark.svelte';
  import { swarmFace } from '../../plugins/sdk/swarm-face.svelte';
  import SwarmRowFace from '../swarm-membership/SwarmRowFace.svelte';
  import type { Membership } from '../swarm-membership/member-face';
  import AgentMarks from './AgentMarks.svelte';
  import { faceFacts, showsStatusLight, type AgentMarkFacts, type FaceOptions, type FaceRow } from './agent-marks';

  interface Props {
    row?: FaceRow;
    facts?: AgentMarkFacts;
    lifecycle?: FaceOptions['lifecycle'];
    transport?: FaceOptions['transport'];
    bare?: boolean;
    size?: string | null;
    mark?: boolean;
    name?: string;
    nameClass?: string;
    member?: Membership | null;
  }

  let { row, facts, lifecycle, transport, bare = false, size = null, mark = false, name, nameClass, member = null }: Props = $props();

  const read = $derived<AgentMarkFacts>(facts ?? faceFacts(row ?? {}, { lifecycle, transport }));
</script>


{#snippet lamp()}{#if member && swarmFace.component && showsStatusLight(read.family, read.statusSource)}<SwarmRowFace facts={read} {member} />{:else if showsStatusLight(read.family, read.statusSource)}<StatusLed {bare} {size} status={read.status} unread={read.unread} startupGate={read.startupGate} statusSource={read.statusSource} activityHint={read.activityHint} parkedSummary={read.parkedSummary ?? null} usageLimit={read.usageLimit ?? null} loginExpired={read.loginExpired ?? null} hostOffline={read.hostOffline ?? null} transport={read.transport} />{#if read.stuck}<StuckMark label={read.stuck} session={read.stuckSession ?? null} />{/if}{/if}{/snippet}
{#if mark}<AgentMarks family={read.family} icon={read.icon}>{#snippet light()}{@render lamp()}{/snippet}</AgentMarks>{:else}{@render lamp()}{/if}{#if name !== undefined}<span class={nameClass}>{name}</span>{/if}
