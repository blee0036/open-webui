<script lang="ts">
	import { getContext } from 'svelte';
	import { WEBUI_BASE_URL } from '$lib/constants';
	import { config, user } from '$lib/stores';
	import { getChatContext } from '$lib/components/chat/context';
	import { canUseImages } from '$lib/utils/settings-access';
	import { safeImageUrl } from '$lib/utils/safeImageUrl';
	import Image from '$lib/components/common/Image.svelte';
	import Download from '$lib/components/icons/Download.svelte';
	import EditPencil from '$lib/components/icons/EditPencil.svelte';

	type ImageFile = { id?: string; url: string; name?: string; content_type?: string };

	const i18n = getContext<any>('i18n');
	const { editImage } = getChatContext();

	export let images: ImageFile[] = [];
	/** Whether the viewer can go on in this chat. */
	export let editable = true;

	$: canEdit = editable && !!editImage && canUseImages({ user: $user, config: $config });

	/** Images that could not be loaded, such as ones deleted since. */
	let failed: Record<string, boolean> = {};

	const fileId = (image: ImageFile) =>
		image.id ?? image.url?.match(/\/api\/v1\/files\/([^/]+)\/content/)?.[1];
	const downloadUrl = (image: ImageFile) => {
		const id = fileId(image);
		return id
			? `${WEBUI_BASE_URL}/api/v1/files/${id}/content?attachment=true`
			: safeImageUrl(image.url);
	};

	const actionClass =
		'flex items-center gap-1 rounded-lg bg-black/60 px-2 py-1.5 text-xs text-white backdrop-blur-sm transition hover:bg-black/80 focus-visible:outline-2 focus-visible:outline-white';
</script>

<div class="my-1 {images.length > 1 ? 'grid max-w-2xl grid-cols-2 items-start gap-2' : 'w-full'}">
	{#each images as image}
		{@const id = fileId(image)}
		<!-- The minimum leaves room for the buttons on a narrow image. -->
		<div class="group/image relative w-fit min-w-40">
			<Image
				src={image.url}
				alt={image.name || $i18n.t('Generated Image')}
				imageClassName="max-h-[min(26rem,55vh)] max-w-full rounded-lg"
				onError={() => (failed = { ...failed, [image.url]: true })}
			/>
			{#if !failed[image.url]}
				<div
					class="absolute end-2 bottom-2 flex gap-1 transition-opacity group-focus-within/image:opacity-100 group-hover/image:opacity-100 [@media(hover:hover)]:opacity-0"
				>
					{#if canEdit && id}
						<button
							type="button"
							class={actionClass}
							on:click={() =>
								editImage?.({ id, name: image.name, content_type: image.content_type })}
						>
							<EditPencil className="size-3.5" />
							{$i18n.t('Edit this image')}
						</button>
					{/if}
					<a
						href={downloadUrl(image)}
						download={image.name || ''}
						class={actionClass}
						aria-label={$i18n.t('Download')}
					>
						<Download className="size-3.5" />
					</a>
				</div>
			{/if}
		</div>
	{/each}
</div>
