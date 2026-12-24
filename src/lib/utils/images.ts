import { getAccessToken } from '$lib/stores/session';
import { get } from 'svelte/store';
import { v4 as uuidv4 } from 'uuid';
import { getImageModels } from '$lib/apis/images';
import { imageModels, type ImageModel, type ImageOptions } from '$lib/stores';

export type ImageCapability = 'image_generation' | 'image_edit';
export type ImageCapabilities = Record<ImageCapability, boolean>;

/** What a connection type can do: ComfyUI needs the matching workflow, AUTOMATIC1111 cannot edit. */
export const getSupportedImageCapabilities = (
	type: string,
	config: { workflow?: string; edit_workflow?: string } = {}
): ImageCapabilities => {
	if (type === 'automatic1111') return { image_generation: true, image_edit: false };
	if (type === 'comfyui') {
		return { image_generation: !!config.workflow, image_edit: !!config.edit_workflow };
	}
	return { image_generation: true, image_edit: true };
};

let loading: Promise<void> | null = null;

/** Loads the image models and their options once, so the image settings open filled in. An empty list is retried. */
export const loadImageModels = () => {
	if (get(imageModels)?.length) return;
	loading ??= getImageModels(getAccessToken())
		.catch(() => [])
		.then((models) => imageModels.set(models))
		.finally(() => (loading = null));
	return loading;
};

/** The model an image is made with: the picked one, else the default. */
export const getImageModel = (models: ImageModel[] | null, id: string) =>
	models?.find((model) => model.id === id) ?? models?.find((model) => model.default) ?? models?.[0];

/** The picked options the model has; the others are kept for when the model changes back. */
export const getSupportedImageOptions = (options: ImageOptions, model?: ImageModel) => {
	const { aspect_ratio, resolution, quality, n = 1 } = options;
	const has = model?.options;
	// Until the models are in, the server decides what applies.
	const pick = (value?: string, values?: string[]) =>
		value && (!has || values?.includes(value)) ? value : undefined;
	const supported: ImageOptions = {
		aspect_ratio: pick(aspect_ratio, has?.aspect_ratios),
		resolution: pick(resolution, has?.resolutions),
		quality: pick(quality, has?.qualities),
		n: n > 1 ? Math.min(n, has?.max_n ?? 4) : undefined
	};
	return Object.fromEntries(
		Object.entries(supported).filter(([, value]) => value !== undefined)
	) as ImageOptions;
};

/** The `image_generation` feature of a chat request. */
export const getImageFeature = (
	models: ImageModel[] | null,
	modelId: string,
	options: ImageOptions
) => {
	const picked = {
		...(modelId && { model: modelId }),
		...getSupportedImageOptions(options, getImageModel(models, modelId))
	};
	return Object.keys(picked).length ? picked : true;
};

/** A stored image as an attachment of the message input, like one uploaded there. */
export const getImageAttachment = (file: { id: string; name?: string; content_type?: string }) => ({
	type: 'file',
	file: {
		id: file.id,
		filename: file.name ?? '',
		meta: { name: file.name ?? '', content_type: file.content_type ?? 'image/png' }
	},
	id: file.id,
	url: file.id,
	name: file.name ?? '',
	content_type: file.content_type ?? 'image/png',
	status: 'uploaded',
	size: 0,
	error: '',
	itemId: uuidv4()
});
