<!-- the plugin's own -->
<script lang="ts">
    import LocationPanel from './LocationPanel.svelte';
    import StoragePanel from './StoragePanel.svelte';
    import ScopePanel from './ScopePanel.svelte';
    import OffloadedList from './OffloadedList.svelte';
</script>

<div data-save-settings>
    <LocationPanel />
    <StoragePanel />
    <ScopePanel />
    <OffloadedList />
</div>
