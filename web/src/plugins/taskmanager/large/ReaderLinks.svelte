<script lang="ts">
  import { t } from '../../sdk';
  import { messageTime, type TaskMessage } from './task-bridge';
  import { issueNumber } from '../task-manager-github-issue';
  import { buildsOf, commitsOf, wentLiveOf } from './reader-model';

  let { item, onJump }: { item: { thread: readonly TaskMessage[]; github_issue?: string | null; review_link?: string | null }; onJump: (message: number) => void } = $props();
  const number = $derived(issueNumber(item.github_issue));
  const commits = $derived(commitsOf(item.thread));
  const builds = $derived(buildsOf(item.thread));
  const live = $derived(wentLiveOf(item.thread));
  const review = $derived((item.review_link ?? '').trim());
  const reviewHref = $derived(/^https?:\/\//i.test(review) ? review : '');
  const none = $derived(t('cplug.taskmanager.large.links.none'));
</script>

<div class="lv-sec" data-task-manager-large-links>
  <dl class="lv-kv">
    <dt>{t('cplug.taskmanager.large.links.issue')}</dt>
    <dd>{#if number && item.github_issue}<a href={item.github_issue} target="_blank" rel="noopener noreferrer" aria-label={t('cplug.taskmanager.github_issue.open', { number })}>#{number}</a>{:else}<span class="lv-dim">{none}</span>{/if}</dd>
    <dt>{t('cplug.taskmanager.large.links.review')}</dt>
    <dd>{#if reviewHref}<a href={reviewHref} target="_blank" rel="noopener noreferrer">{review}</a>{:else if review}{review}{:else}<span class="lv-dim">{none}</span>{/if}</dd>
    <dt>{t('cplug.taskmanager.large.links.commits')}</dt>
    <dd>{#if commits.length}<span class="lv-chips">{#each commits as c (c.sha)}<button type="button" data-btn="row" class="lv-chip lv-link" onclick={() => onJump(c.message)}>{c.sha}</button>{/each}</span>{:else}<span class="lv-dim">{none}</span>{/if}</dd>
    <dt>{t('cplug.taskmanager.large.links.build')}</dt>
    <dd>{#if builds.length}{builds.join(', ')}{:else}<span class="lv-dim">{none}</span>{/if}</dd>
    <dt>{t('cplug.taskmanager.large.links.live')}</dt>
    <dd>{#if live}{messageTime(live.at)} <button type="button" data-btn="row" class="lv-link" onclick={() => onJump(live.message)}>{t('cplug.taskmanager.large.read')}</button>{:else}<span class="lv-dim">{t('cplug.taskmanager.large.links.not_yet')}</span>{/if}</dd>
  </dl>
</div>
