<script lang="ts">
	import { getAccessToken } from '$lib/stores/session';
	import { getContext, tick } from 'svelte';
	import { config, mobile, settings, user, type Model } from '$lib/stores';
	import Controls from '../Controls/Controls.svelte';
	import ChevronDown from '$lib/components/icons/ChevronDown.svelte';
	import Dropdown from '$lib/components/common/Dropdown.svelte';
	import DropdownMenu from '$lib/components/common/DropdownMenu.svelte';
	import DropdownSub from '$lib/components/common/DropdownSub.svelte';
	import ModelControlSlider from './ModelControlSlider.svelte';
	import type { ModelControl } from '$lib/apis';
	import { updateUserSettings } from '$lib/apis/users';
	import { toast } from 'svelte-sonner';
	import ChevronRight from '$lib/components/icons/ChevronRight.svelte';
	import ChevronLeft from '$lib/components/icons/ChevronLeft.svelte';
	import Check from '$lib/components/icons/Check.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import Knobs from '$lib/components/icons/Knobs.svelte';
	import LightBulb from '$lib/components/icons/LightBulb.svelte';
	import { localizeModelControls, resolveLocalizedModelName } from '$lib/utils/localizedContent';
	import {
		COMPACTION_KEY,
		compactionLimits,
		defaultCompactionThreshold,
		formatTokenCount,
		usableCompactionControl,
		type CompactionLimits
	} from '$lib/utils/compaction';
	import { getChatContext } from '$lib/components/chat/context';

	const { models } = getChatContext();

	const i18n: any = getContext('i18n');
	export let selectedModels: string[] = [];
	export let chatFiles: any[] = [];
	export let params: Record<string, any> = {};
	export let onParamChange: (key: string, value: unknown) => void = () => {};
	let controlsOpen = false;
	$: controlsAllowed = $user?.role === 'admin' || ($user?.permissions?.chat?.controls ?? true);
	let saving = false;
	$: modelControls = $settings?.params?.model_controls ?? {};
	let active: {
		model: Model;
		key: string;
		control: ModelControl;
		trigger: HTMLButtonElement;
	} | null = null;
	const back = async () => {
		const trigger = active?.trigger;
		active = null;
		await tick();
		if (trigger) document.getElementById(trigger.id)?.focus();
	};
	$: available = selectedModels
		.map((id) => ($models ?? []).find((model) => model.id === id))
		.filter(
			(model): model is Model =>
				!!model &&
				!('owner_id' in model && model.owner_id) &&
				!('pipe' in model && model.pipe) &&
				Object.keys(model.info?.params?.model_controls ?? {}).length > 0
		);
	// The built-in reasoning effort menu (backend utils/reasoning_presets.py) sits next to the
	// model name when one model is selected, instead of inside the model controls menu.
	const EFFORT_KEY = 'reasoning_effort';
	let effortOpen = false;
	$: effortModel =
		selectedModels.length === 1 &&
		available.length === 1 &&
		available[0].info?.params?.model_controls?.[EFFORT_KEY]
			? available[0]
			: null;
	$: effortControl = effortModel
		? localizeModelControls(effortModel, $i18n.language)[EFFORT_KEY]
		: null;
	$: effortChoice = effortModel ? modelControls[effortModel.id]?.[EFFORT_KEY] : undefined;
	// The built-in compaction menu (backend utils/compaction_presets.py) only shows while
	// compaction is on, without picks above the administrator's cap.
	$: compaction = compactionLimits($config?.features);
	const menuControls = (model: Model, language: string, limits: CompactionLimits | null) => {
		const { [COMPACTION_KEY]: compactionControl, ...controls } = localizeModelControls(
			model,
			language
		);
		const usable = usableCompactionControl(compactionControl, limits);
		return usable ? { ...controls, [COMPACTION_KEY]: usable } : controls;
	};
	// What "Default" stands for: the default option, or for compaction the threshold that applies.
	const defaultLabel = (key: string, control: ModelControl, limits: CompactionLimits | null) =>
		key === COMPACTION_KEY && limits
			? formatTokenCount(defaultCompactionThreshold(control, limits))
			: control.options[control.default ?? '']?.label;
	// Controls left for the model controls menu, keyed by model id.
	$: menuEntries = Object.fromEntries(
		available.map((model) => [
			model.id,
			Object.entries(menuControls(model, $i18n.language, compaction)).filter(
				([key]) => !(effortModel && model.id === effortModel.id && key === EFFORT_KEY)
			)
		])
	);
	$: menuModels = available.filter((model) => menuEntries[model.id]?.length > 0);
	$: rowClass = `focus-ring flex h-[1.6875rem] w-full cursor-pointer select-none items-center gap-2 rounded-xl px-2 text-start text-[0.8125rem] font-normal text-base-700 outline-hidden transition-colors duration-75 dark:text-base-100 ${$settings?.highContrastMode ? 'hover:bg-base-200! dark:hover:bg-base-800!' : 'hover:bg-base-50/40! dark:hover:bg-base-800/40!'}`;
	$: selectedClass = $settings?.highContrastMode
		? 'bg-base-200 dark:bg-base-800'
		: 'bg-base-50/70 dark:bg-base-800/60';
	const select = async (modelId: string, controlId: string, value: string) => {
		const previous = modelControls;
		const modelOptions = { ...modelControls[modelId] };
		if (value) modelOptions[controlId] = value;
		else delete modelOptions[controlId];
		settings.set({
			...$settings,
			params: {
				...$settings.params,
				model_controls: { ...modelControls, [modelId]: modelOptions }
			}
		});
		saving = true;
		try {
			if (!(await updateUserSettings(getAccessToken(), { ui: { params: $settings.params } }))) {
				throw new Error($i18n.t('Failed to save settings'));
			}
		} catch (error) {
			settings.set({ ...$settings, params: { ...$settings.params, model_controls: previous } });
			toast.error(String(error));
		} finally {
			saving = false;
		}
	};
</script>

{#snippet summary(model: Model, key: string, control: ModelControl)}
	<span class="min-w-0 flex-1 truncate text-start">{control.label}</span>
	<span class="max-w-[55%] truncate text-base-500 dark:text-base-400">
		<!-- Compaction says "Default · 252K" until picked, since its default can be capped lower. -->
		{control.options[
			modelControls[model.id]?.[key] ?? (key === COMPACTION_KEY ? '' : (control.default ?? ''))
		]?.label ??
			[$i18n.t('Default'), defaultLabel(key, control, compaction)].filter(Boolean).join(' · ')}
	</span>
	<ChevronRight className="size-3.5 shrink-0 text-base-400" />
{/snippet}

{#snippet choices(model: Model, key: string, control: ModelControl)}
	{#if control.description}
		<p class="px-2 py-1.5 text-xs leading-4 text-base-500 dark:text-base-400">
			{control.description}
		</p>
	{/if}
	<button
		type="button"
		role="menuitemradio"
		disabled={saving}
		aria-checked={!modelControls[model.id]?.[key]}
		class={`${rowClass} ${!modelControls[model.id]?.[key] ? selectedClass : ''}`}
		on:click={() => {
			effortOpen = false;
			select(model.id, key, '');
		}}
	>
		<span class="min-w-0 flex-1 truncate text-start">
			{$i18n.t('Default')}{#if defaultLabel(key, control, compaction)}{' · '}{defaultLabel(
					key,
					control,
					compaction
				)}{/if}
		</span>
		{#if !modelControls[model.id]?.[key]}<Check className="size-3! shrink-0" />{/if}
	</button>
	{#each Object.entries(control.options) as [value, option] (value)}
		<button
			type="button"
			role="menuitemradio"
			disabled={saving}
			aria-checked={modelControls[model.id]?.[key] === value}
			class={`${rowClass} ${modelControls[model.id]?.[key] === value ? selectedClass : ''}`}
			on:click={() => {
				effortOpen = false;
				select(model.id, key, value);
			}}
		>
			<span class="min-w-0 flex-1 truncate text-start">{option.label}</span>
			{#if modelControls[model.id]?.[key] === value}<Check className="size-3! shrink-0" />{/if}
		</button>
	{/each}
{/snippet}

{#if effortModel && effortControl}
	<Dropdown align="end" visualViewportAware bind:show={effortOpen}>
		<Tooltip content={effortControl.label} placement="top">
			<button
				type="button"
				aria-label={effortControl.label}
				aria-haspopup="menu"
				class={`mr-1 flex shrink-0 items-center gap-1 rounded-lg px-1.5 py-1 text-[0.8125rem] transition-colors hover:bg-base-50/40 dark:hover:bg-base-800/40 ${effortChoice ? 'text-base-700 dark:text-base-200' : 'text-base-500 dark:text-base-400'}`}
			>
				<LightBulb className="size-4" />
				{#if effortChoice && effortControl.options[effortChoice]}
					<span class="whitespace-nowrap">{effortControl.options[effortChoice].label}</span>
				{/if}
			</button>
		</Tooltip>
		<div slot="content">
			<DropdownMenu className="w-48 max-w-[calc(100vw-2rem)]">
				<div class="px-2 pt-1 pb-0.5 text-xs text-base-400 dark:text-base-500">
					{effortControl.label}
				</div>
				{@render choices(effortModel, EFFORT_KEY, effortControl)}
			</DropdownMenu>
		</div>
	</Dropdown>
{/if}

{#if controlsAllowed || menuModels.length > 0}
	<Dropdown
		align="end"
		visualViewportAware
		maxHeight="min(21rem, calc(100dvh - 2rem))"
		contentClass="overscroll-contain scrollbar-thin"
		onOpenChange={(open) => {
			active = null;
			controlsOpen = open && menuModels.length === 0;
		}}
	>
		<Tooltip content={$i18n.t('Model controls')} placement="top">
			<button
				type="button"
				aria-label={$i18n.t('Model controls')}
				class="me-2 high-contrast:max-md:me-0 high-contrast:max-md:size-7.5 flex shrink-0 items-center justify-center text-base-500 transition-colors hover:text-base-700 dark:text-base-400 dark:hover:text-base-200"
			>
				<Knobs className="size-4" />
			</button>
		</Tooltip>
		<div slot="content">
			<DropdownMenu
				className="w-70 max-w-[calc(100vw-2rem)] max-h-[min(21rem,calc(100dvh-2rem))] overflow-y-auto overscroll-contain scrollbar-thin"
			>
				{#if $mobile && active}
					<button type="button" aria-label={$i18n.t('Back')} on:click={back}>
						<ChevronLeft className="size-3.5" />
						<span>{active.control.label}</span>
					</button>
					{@render choices(active.model, active.key, active.control)}
				{:else}
					{#each menuModels as model (model.id)}
						{#if selectedModels.length > 1}
							<div class="truncate px-2 pt-1.5 pb-0.5 text-xs text-base-400 dark:text-base-500">
								{resolveLocalizedModelName(model, $i18n.language)}
							</div>
						{/if}
						{#each menuEntries[model.id] ?? [] as [key, control] (key)}
							{#if control.display === 'slider'}
								<ModelControlSlider
									{control}
									value={modelControls[model.id]?.[key] ?? ''}
									disabled={saving}
									on:change={(event) => select(model.id, key, event.detail)}
								/>
							{:else if $mobile}
								<button
									type="button"
									aria-label={control.label}
									id={`model-control-${model.id}-${key}`}
									class={rowClass}
									on:click={(event) =>
										(active = { model, key, control, trigger: event.currentTarget })}
								>
									{@render summary(model, key, control)}
								</button>
							{:else}
								<DropdownSub
									maxWidth={240}
									contentClass="w-60 max-h-[calc(100dvh-2rem)] overflow-y-auto scrollbar-thin"
								>
									<button
										slot="trigger"
										type="button"
										aria-label={control.label}
										aria-haspopup="menu"
										class={rowClass}
									>
										{@render summary(model, key, control)}
									</button>
									{@render choices(model, key, control)}
								</DropdownSub>
							{/if}
						{/each}
					{/each}
					{#if controlsAllowed}
						{#if menuModels.length}<hr class="border-base-200/30 dark:border-base-700/25" />{/if}
						<button
							type="button"
							class={`${rowClass} text-xs!`}
							aria-expanded={controlsOpen}
							on:click={() => (controlsOpen = !controlsOpen)}
						>
							<Tooltip
								as="span"
								content={$i18n.t(
									'Configure chat files, valves, system prompt, and advanced parameters.'
								)}
								allowHTML={false}
							>
								<span
									class="cursor-help underline decoration-dotted decoration-base-400/70 underline-offset-4 dark:decoration-base-500"
								>
									{$i18n.t('Controls')}
								</span>
							</Tooltip>
							<ChevronDown
								className={`ms-auto size-3.5 text-base-400 ${controlsOpen ? 'rotate-180' : ''}`}
								strokeWidth="1.5"
							/>
						</button>
						{#if controlsOpen}
							<div class="px-1.5 pb-1">
								<Controls embed={true} bind:chatFiles bind:params {onParamChange} />
							</div>
						{/if}
					{/if}
				{/if}
			</DropdownMenu>
		</div>
	</Dropdown>
{/if}
