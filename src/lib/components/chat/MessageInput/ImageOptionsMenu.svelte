<script lang="ts">
	import { getContext, onMount } from 'svelte';
	import { config, imageModels, user, type ImageModel, type ImageOptions } from '$lib/stores';
	import { getImageModel, getSupportedImageOptions, loadImageModels } from '$lib/utils/images';
	import {
		imagePriceLabel,
		loadModelPrices,
		modelPrices,
		usdAmount
	} from '$lib/components/team/modelPrices';
	import Dropdown from '$lib/components/common/Dropdown.svelte';
	import ChevronDown from '$lib/components/icons/ChevronDown.svelte';
	import Photo from '$lib/components/icons/Photo.svelte';

	const i18n = getContext<any>('i18n');

	/** The picked image model; empty for the default one. */
	export let modelId = '';
	export let options: ImageOptions = {};
	/** Turns image generation off, where that is possible. */
	export let onDisable: (() => void) | null = null;

	type Key = 'aspect_ratio' | 'resolution' | 'quality';

	let show = false;

	onMount(() => void loadImageModels());
	$: if (show) void loadImageModels();

	$: model = getImageModel($imageModels, modelId);
	$: defaultModel = getImageModel($imageModels, '');
	$: picked = getSupportedImageOptions(options, model);
	$: qualities = {
		low: $i18n.t('Low'),
		medium: $i18n.t('Medium'),
		high: $i18n.t('High'),
		xhigh: $i18n.t('Extra high'),
		max: $i18n.t('Highest')
	} as Record<string, string>;
	$: groups = (
		[
			{
				key: 'aspect_ratio',
				label: $i18n.t('Aspect ratio'),
				values: model?.options?.aspect_ratios
			},
			{ key: 'resolution', label: $i18n.t('Resolution'), values: model?.options?.resolutions },
			{ key: 'quality', label: $i18n.t('Quality'), values: model?.options?.qualities }
		] as { key: Key; label: string; values?: string[] }[]
	).filter(({ values }) => values?.length);
	$: summary = [
		picked.aspect_ratio,
		picked.resolution,
		picked.quality && (qualities[picked.quality] ?? picked.quality),
		picked.n && `×${picked.n}`
	].filter(Boolean);

	$: if (show && $config?.features?.enable_quota) void loadModelPrices();
	$: priceOf = (item?: ImageModel) =>
		$modelPrices?.enabled && item ? $modelPrices.prices[item.model] : undefined;
	$: withPrice = (text: string, item?: ImageModel) =>
		[text, imagePriceLabel($modelPrices, item?.model, $i18n.t)].filter(Boolean).join(' · ');
	// What sending costs; a plan that counts requests charges no money.
	$: imagePrice = priceOf(model)?.per_image ? priceOf(model)?.per_call : undefined;
	$: total =
		imagePrice !== undefined && $modelPrices?.unit === 'credits'
			? usdAmount(imagePrice * (picked.n ?? 1))
			: undefined;

	const set = (key: keyof ImageOptions, value?: string | number) => {
		const { [key]: _, ...rest } = options;
		options = value ? { ...rest, [key]: value } : rest;
	};

	const chipClass = (selected: boolean) =>
		`flex min-w-9 items-center justify-center gap-1.5 rounded-lg border px-2 py-1 text-xs transition ${
			selected
				? 'border-sky-500/50 bg-sky-50 text-sky-600 dark:bg-sky-400/10 dark:text-sky-300'
				: 'border-base-100 text-base-600 hover:bg-base-50 dark:border-base-800 dark:text-base-300 dark:hover:bg-base-800'
		}`;

	/** A small outline in the shape of the ratio. */
	const ratioStyle = (ratio: string) => {
		const [width, height] = ratio.split(':').map(Number);
		const scale = 11 / Math.max(width, height);
		return `width: ${Math.max(width * scale, 4)}px; height: ${Math.max(height * scale, 4)}px;`;
	};
</script>

<Dropdown bind:show align="start" role="dialog" ariaLabel={$i18n.t('Image settings')}>
	<button
		type="button"
		aria-label={$i18n.t('Image settings')}
		title={model?.name}
		class="flex max-w-full items-center gap-1.5 overflow-hidden rounded-full border border-sky-200/40 bg-sky-50 p-[0.375rem] text-sm text-sky-500 transition-colors duration-300 hover:bg-sky-100 focus:outline-hidden dark:border-sky-500/20 dark:bg-sky-400/10 dark:text-sky-300 dark:hover:bg-sky-700/10"
	>
		<Photo className="size-4 shrink-0" strokeWidth="1.75" />
		<span data-input-label class="pe-1 text-xs whitespace-nowrap"
			>{summary.join(' · ') || $i18n.t('Image')}</span
		>
		<ChevronDown className="me-1 size-3 shrink-0" strokeWidth="2" />
	</button>

	<div slot="content">
		<div
			class="app-dropdown-menu flex w-72 max-w-[calc(100vw-2rem)] flex-col gap-3 rounded-xl border border-base-100 bg-base-0 p-3 text-sm shadow-lg dark:border-base-800 dark:bg-base-850 dark:text-base-0"
		>
			{#if $imageModels && !$imageModels.length}
				<p class="text-xs leading-5 text-base-600 dark:text-base-300">
					{#if $user?.role === 'admin'}
						{$i18n.t(
							'No image model is available. Check the image connections in the admin settings.'
						)}
						<a class="underline" href="/admin/settings/images">{$i18n.t('Open Settings')}</a>
					{:else}
						{$i18n.t('No image model is available. Please contact your administrator.')}
					{/if}
				</p>
			{/if}

			{#if ($imageModels ?? []).length > 1}
				<label class="flex flex-col gap-1.5">
					<span class="text-xs text-base-500">{$i18n.t('Image model')}</span>
					<select
						bind:value={modelId}
						class="w-full rounded-lg border border-base-100 bg-transparent px-2 py-1.5 text-xs outline-hidden dark:border-base-800 dark:bg-base-850"
					>
						<option value="">
							{defaultModel
								? withPrice(
										$i18n.t('Default ({{name}})', { name: defaultModel.name }),
										defaultModel
									)
								: $i18n.t('Default')}
						</option>
						{#each $imageModels ?? [] as item (item.id)}
							<option value={item.id}>{withPrice(item.name, item)}</option>
						{/each}
					</select>
				</label>
			{/if}

			{#each groups as { key, label, values } (key)}
				{@const automatic = model?.options?.defaults?.[key]}
				<div class="flex flex-col gap-1.5" role="group" aria-label={label}>
					<span class="text-xs text-base-500">{label}</span>
					<div class="flex flex-wrap gap-1">
						<button
							type="button"
							aria-pressed={!picked[key]}
							class={chipClass(!picked[key])}
							on:click={() => set(key)}
						>
							{automatic
								? `${$i18n.t('Auto')} (${qualities[automatic] ?? automatic})`
								: $i18n.t('Auto')}
						</button>
						{#each values ?? [] as value (value)}
							<button
								type="button"
								aria-pressed={picked[key] === value}
								class={chipClass(picked[key] === value)}
								on:click={() => set(key, value)}
							>
								{#if key === 'aspect_ratio'}
									<span
										class="rounded-[2px] border border-current opacity-70"
										style={ratioStyle(value)}
										aria-hidden="true"
									></span>
								{/if}
								{qualities[value] ?? value}
							</button>
						{/each}
					</div>
				</div>
			{/each}

			{#if !$imageModels || $imageModels.length}
				<div class="flex flex-col gap-1.5" role="group" aria-label={$i18n.t('Number of images')}>
					<span class="text-xs text-base-500">{$i18n.t('Number of images')}</span>
					<div class="flex gap-1">
						{#each Array.from({ length: model?.options?.max_n ?? 4 }, (_, index) => index + 1) as n (n)}
							<button
								type="button"
								aria-pressed={(picked.n ?? 1) === n}
								class={chipClass((picked.n ?? 1) === n)}
								on:click={() => set('n', n > 1 ? n : undefined)}>{n}</button
							>
						{/each}
					</div>
					{#if total !== undefined}
						<span class="text-xs text-base-500"
							>{$i18n.t('Cost: ${{amount}}', { amount: total })}</span
						>
					{:else if (picked.n ?? 1) > 1}
						<span class="text-xs text-base-500"
							>{$i18n.t('Every image is charged separately.')}</span
						>
					{/if}
				</div>
			{/if}

			{#if onDisable}
				<button
					type="button"
					class="-mx-1 rounded-lg px-1 py-1 text-start text-xs text-base-500 hover:text-base-800 dark:hover:text-base-100"
					on:click={() => {
						show = false;
						onDisable?.();
					}}>{$i18n.t('Turn off image generation')}</button
				>
			{/if}
		</div>
	</div>
</Dropdown>
