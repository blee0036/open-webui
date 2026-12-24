<script lang="ts">
	import { getAccessToken } from '$lib/stores/session';
	import { getContext, onMount } from 'svelte';
	import { toast } from 'svelte-sonner';
	import { goto } from '$app/navigation';
	import { WEBUI_BASE_URL } from '$lib/constants';
	import { config, pendingImageRequest, user, WEBUI_NAME, type ImageOptions } from '$lib/stores';
	import { deleteFileById, uploadFile } from '$lib/apis/files';
	import { getImageLibrary, type LibraryImage } from '$lib/apis/images';
	import {
		convertHeicToJpeg,
		copyToClipboard,
		isHeicImage,
		isRasterImageContentType
	} from '$lib/utils';
	import { getImageAttachment } from '$lib/utils/images';
	import { canUseImages } from '$lib/utils/settings-access';
	import PageShell from '$lib/components/team/PageShell.svelte';
	import ImageOptionsMenu from '$lib/components/chat/MessageInput/ImageOptionsMenu.svelte';
	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import Loader from '$lib/components/common/Loader.svelte';
	import Modal from '$lib/components/common/Modal.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Photo from '$lib/components/icons/Photo.svelte';
	import Plus from '$lib/components/icons/Plus.svelte';
	import XMark from '$lib/components/icons/XMark.svelte';

	const i18n = getContext<any>('i18n');

	type Reference = { key: number; file: File; preview: string; id: string; failed: boolean };

	// What to make
	let prompt = '';
	let references: Reference[] = [];
	let modelId = '';
	let options: ImageOptions = {};
	let fileInput: HTMLInputElement;
	let referenceKey = 0;

	// What was made
	let images: LibraryImage[] = [];
	let next: string | null = null;
	let loading = true;
	let error = '';
	let query = '';
	let searchTimer: ReturnType<typeof setTimeout>;
	let request = 0;
	let broken: Record<string, boolean> = {};

	let selected: LibraryImage | null = null;
	let showDetails = false;
	let showDelete = false;

	$: allowed = canUseImages({ user: $user, config: $config });
	$: uploading = references.some((item) => !item.id && !item.failed);
	$: if (!showDetails && !showDelete) selected = null;

	const contentUrl = (image: LibraryImage) => `${WEBUI_BASE_URL}${image.url}`;

	const load = async (more = false) => {
		if (more && (loading || !next)) return;
		const current = ++request;
		loading = true;
		try {
			const page = await getImageLibrary(getAccessToken(), {
				before: more ? next : null,
				q: query.trim()
			});
			if (current !== request) return;
			images = more ? [...images, ...page.items] : page.items;
			next = page.next;
			error = '';
		} catch (e) {
			if (current === request) {
				error = `${e}`;
				// Scrolling asks again many times a second; after a failure, wait for the button.
				next = null;
			}
		} finally {
			if (current === request) loading = false;
		}
	};

	const search = () => {
		clearTimeout(searchTimer);
		searchTimer = setTimeout(() => load(), 300);
	};

	const addReferences = async (files: File[]) => {
		for (let file of files) {
			if (isHeicImage(file)) file = (await convertHeicToJpeg(file).catch(() => null)) ?? file;
			if (!isRasterImageContentType(file.type)) {
				toast.error($i18n.t('Choose an image file.'));
				continue;
			}
			const key = ++referenceKey;
			const preview = URL.createObjectURL(file);
			references = [...references, { key, file, preview, id: '', failed: false }];
			uploadFile(getAccessToken(), file, null, false)
				.then((uploaded) => {
					if (!uploaded?.id) throw $i18n.t('Failed to upload file.');
					references = references.map((item) =>
						item.key === key ? { ...item, id: uploaded.id } : item
					);
				})
				.catch((e) => {
					toast.error(`${e}`);
					removeReference(key);
				});
		}
	};

	const removeReference = (key: number) => {
		const item = references.find((reference) => reference.key === key);
		if (item) URL.revokeObjectURL(item.preview);
		references = references.filter((reference) => reference.key !== key);
	};

	const start = async () => {
		if (!prompt.trim() || uploading) return;
		pendingImageRequest.set({
			prompt: prompt.trim(),
			files: references.map(({ id, file }) =>
				getImageAttachment({ id, name: file.name, content_type: file.type })
			),
			modelId,
			options
		});
		await goto('/');
	};

	const edit = async (image: LibraryImage) => {
		pendingImageRequest.set({
			prompt: '',
			files: [
				getImageAttachment({
					id: image.id,
					name: image.name,
					content_type: image.content_type ?? undefined
				})
			],
			modelId,
			options
		});
		await goto('/');
	};

	const remove = async () => {
		const image = selected;
		if (!image) return;
		try {
			await deleteFileById(getAccessToken(), image.id);
			images = images.filter((item) => item.id !== image.id);
			showDetails = false;
		} catch (e) {
			toast.error(`${e}`);
		}
	};

	onMount(() => {
		void load();
		return () => {
			clearTimeout(searchTimer);
			for (const item of references) URL.revokeObjectURL(item.preview);
		};
	});

	const buttonClass =
		'rounded-xl border border-gray-100 px-3 py-2 text-sm transition hover:bg-gray-50 dark:border-gray-800 dark:hover:bg-gray-800';
</script>

<svelte:head>
	<title>{$i18n.t('Images')} • {$WEBUI_NAME}</title>
</svelte:head>

<PageShell title={$i18n.t('Images')} wide>
	{#if allowed}
		<form
			class="mx-auto mb-8 max-w-3xl rounded-2xl border border-gray-100 bg-white p-3 dark:border-gray-800 dark:bg-gray-900"
			on:submit|preventDefault={start}
		>
			{#if references.length}
				<div class="mb-2 flex flex-wrap gap-2">
					{#each references as item (item.key)}
						<div class="relative">
							<img
								src={item.preview}
								alt={item.file.name}
								class="size-14 rounded-xl object-cover {item.id ? '' : 'opacity-50'}"
							/>
							{#if !item.id}
								<div class="absolute inset-0 flex items-center justify-center">
									<Spinner className="size-4" />
								</div>
							{/if}
							<button
								type="button"
								class="absolute -end-1 -top-1 rounded-full border border-gray-200 bg-white p-0.5 text-gray-900"
								aria-label={$i18n.t('Remove image')}
								on:click={() => removeReference(item.key)}><XMark className="size-3" /></button
							>
						</div>
					{/each}
				</div>
			{/if}
			<textarea
				bind:value={prompt}
				rows="2"
				class="w-full resize-none bg-transparent px-1 text-sm outline-hidden"
				aria-label={$i18n.t('Describe the image you want')}
				placeholder={$i18n.t('Describe the image you want')}
				on:keydown={(event) => {
					if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
						event.preventDefault();
						void start();
					}
				}}
				on:paste={(event) => {
					const files = [...(event.clipboardData?.files ?? [])];
					if (!files.length) return;
					event.preventDefault();
					void addReferences(files);
				}}
			></textarea>
			<div class="mt-1 flex items-center gap-2">
				<input
					bind:this={fileInput}
					type="file"
					accept="image/*"
					multiple
					hidden
					on:change={() => {
						void addReferences([...(fileInput.files ?? [])]);
						fileInput.value = '';
					}}
				/>
				<button
					type="button"
					class="rounded-full p-2 text-gray-600 hover:bg-gray-50 dark:text-gray-300 dark:hover:bg-gray-800"
					aria-label={$i18n.t('Add reference images')}
					title={$i18n.t('Add reference images')}
					on:click={() => fileInput.click()}><Plus className="size-4" /></button
				>
				<ImageOptionsMenu bind:modelId bind:options />
				<div class="flex-1"></div>
				<button
					type="submit"
					disabled={!prompt.trim() || uploading}
					class="rounded-xl bg-gray-900 px-4 py-2 text-sm text-white disabled:opacity-40 dark:bg-gray-100 dark:text-gray-900"
					>{$i18n.t('Start in a new chat')}</button
				>
			</div>
		</form>
	{/if}

	<div class="mb-4 flex items-center gap-3">
		<h2 class="flex-1 text-sm font-medium text-gray-500">{$i18n.t('My images')}</h2>
		<input
			type="search"
			bind:value={query}
			on:input={search}
			class="w-56 max-w-full rounded-xl border border-gray-100 bg-transparent px-3 py-1.5 text-sm outline-hidden dark:border-gray-800"
			aria-label={$i18n.t('Search by prompt')}
			placeholder={$i18n.t('Search by prompt')}
		/>
	</div>

	{#if error}
		<div
			role="alert"
			class="mb-5 rounded-xl bg-red-50 p-4 text-sm text-red-800 dark:bg-red-950 dark:text-red-200"
		>
			{error}
			<button class="underline" on:click={() => load()}>{$i18n.t('Retry')}</button>
		</div>
	{/if}

	{#if images.length}
		<div class="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4 2xl:grid-cols-5">
			{#each images as image (image.id)}
				<button
					type="button"
					class="aspect-square overflow-hidden rounded-2xl bg-gray-50 focus-visible:outline-2 focus-visible:outline-blue-500 dark:bg-gray-800"
					aria-label={image.prompt || image.name}
					title={image.prompt}
					on:click={() => {
						selected = image;
						showDetails = true;
					}}
				>
					{#if broken[image.id]}
						<span class="flex h-full items-center justify-center text-gray-400"
							><Photo className="size-6" /></span
						>
					{:else}
						<img
							src="{WEBUI_BASE_URL}/api/v1/images/library/{image.id}/thumbnail"
							alt=""
							loading="lazy"
							class="h-full w-full object-cover transition hover:scale-[1.02]"
							on:error={() => (broken = { ...broken, [image.id]: true })}
						/>
					{/if}
				</button>
			{/each}
		</div>
		{#if next}
			<Loader on:visible={() => load(true)}>
				<div class="flex justify-center py-6"><Spinner className="size-4" /></div>
			</Loader>
		{/if}
	{:else if loading}
		<div class="flex justify-center py-16"><Spinner className="size-5" /></div>
	{:else if !error}
		<p class="py-16 text-center text-sm text-gray-500">
			{query.trim()
				? $i18n.t('No images match your search.')
				: $i18n.t('Images you make in chats appear here.')}
		</p>
	{/if}
</PageShell>

<Modal bind:show={showDetails} size="xl" ariaLabel={$i18n.t('Image')}>
	{#if selected}
		{@const image = selected}
		<div class="flex max-h-[85dvh] flex-col gap-5 overflow-y-auto p-5 md:flex-row">
			<div class="flex min-w-0 flex-1 items-center justify-center">
				<img
					src={contentUrl(image)}
					alt={image.prompt || image.name}
					class="max-h-[60dvh] max-w-full rounded-xl object-contain md:max-h-[75dvh]"
				/>
			</div>
			<div class="flex w-full flex-col gap-4 md:w-72">
				<div class="flex items-start justify-between gap-2">
					<div class="text-xs leading-5 text-gray-500">
						{#if image.model}<div class="text-gray-800 dark:text-gray-200">{image.model}</div>{/if}
						<div>{new Date(image.created_at * 1000).toLocaleString($i18n.language)}</div>
					</div>
					<button
						class="rounded-lg p-1 hover:bg-gray-50 dark:hover:bg-gray-800"
						aria-label={$i18n.t('Close')}
						on:click={() => (showDetails = false)}><XMark className="size-4" /></button
					>
				</div>
				{#if image.prompt}
					<p
						class="max-h-60 overflow-y-auto text-sm leading-6 break-words whitespace-pre-wrap select-text"
					>
						{image.prompt}
					</p>
				{/if}
				<div class="flex flex-wrap gap-2 md:mt-auto">
					{#if allowed}
						<button
							class="rounded-xl bg-gray-900 px-3 py-2 text-sm text-white dark:bg-gray-100 dark:text-gray-900"
							on:click={() => edit(image)}>{$i18n.t('Edit this image')}</button
						>
					{/if}
					<a class={buttonClass} href="{contentUrl(image)}?attachment=true" download={image.name}
						>{$i18n.t('Download')}</a
					>
					{#if image.chat_id}
						<a class={buttonClass} href="/c/{image.chat_id}">{$i18n.t('Open chat')}</a>
					{/if}
					{#if image.prompt}
						<button
							class={buttonClass}
							on:click={async () => {
								if (await copyToClipboard(image.prompt))
									toast.success($i18n.t('Copied to clipboard'));
							}}>{$i18n.t('Copy prompt')}</button
						>
					{/if}
					<button
						class="{buttonClass} text-red-600 dark:text-red-400"
						on:click={() => (showDelete = true)}>{$i18n.t('Delete')}</button
					>
				</div>
			</div>
		</div>
	{/if}
</Modal>

<ConfirmDialog
	bind:show={showDelete}
	title={$i18n.t('Delete this image?')}
	message={$i18n.t('It also disappears from the chat it was made in. This cannot be undone.')}
	confirmLabel={$i18n.t('Delete')}
	onConfirm={remove}
/>
