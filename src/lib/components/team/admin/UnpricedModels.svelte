<script lang="ts">
	import { createEventDispatcher, getContext } from 'svelte';
	import type { PriceableModel } from '$lib/apis/team';

	const i18n = getContext<any>('i18n');
	const dispatch = createEventDispatcher<{ pick: PriceableModel }>();

	/** Models without a price. */
	export let models: PriceableModel[] = [];
	export let selected = '';

	$: groups = [
		{ name: $i18n.t('Image models'), models: models.filter((model) => model.kind === 'image') },
		{ name: $i18n.t('Chat models'), models: models.filter((model) => model.kind === 'chat') }
	].filter((group) => group.models.length);
</script>

{#if models.length}
	<div class="mb-5 rounded-xl bg-amber-50 p-4 text-sm dark:bg-amber-950/40">
		<h3 class="font-medium text-amber-900 dark:text-amber-200">
			{$i18n.t('Models without a price')} · {models.length}
		</h3>
		<p class="mt-1 text-xs leading-5 text-amber-800 dark:text-amber-300/80">
			{$i18n.t(
				'Members on a plan billed in dollars cannot use these models. Pick one to set its price, or sync prices from upstream below.'
			)}
		</p>
		<div class="mt-3 max-h-72 space-y-3 overflow-y-auto">
			{#each groups as group (group.name)}
				<div>
					<div class="mb-1.5 text-xs text-gray-500">{group.name}</div>
					<div class="flex flex-wrap gap-1.5">
						{#each group.models as model (model.model_id)}
							<button
								type="button"
								class="rounded-lg border px-2.5 py-1.5 text-left text-xs break-all transition {selected ===
								model.model_id
									? 'border-gray-900 bg-gray-900 text-white dark:border-gray-100 dark:bg-gray-100 dark:text-gray-900'
									: 'border-amber-200 bg-white hover:border-amber-400 dark:border-amber-900 dark:bg-gray-900 dark:hover:border-amber-700'}"
								aria-pressed={selected === model.model_id}
								on:click={() => dispatch('pick', model)}>{model.model_id}</button
							>
						{/each}
					</div>
				</div>
			{/each}
		</div>
	</div>
{:else}
	<p class="mb-5 text-sm text-gray-500">{$i18n.t('Every chat and image model has a price.')}</p>
{/if}
