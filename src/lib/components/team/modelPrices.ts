import { writable, get } from 'svelte/store';
import { getModelPrices, type ModelPriceList, type ModelPriceSummary } from '$lib/apis/team';

/** Member-visible model rates, loaded when the model list opens (team quota mode only). */
export const modelPrices = writable<ModelPriceList | null>(null);

let loading: Promise<void> | null = null;

export const loadModelPrices = () => {
	loading ??= getModelPrices()
		.then((list) => modelPrices.set(list))
		.catch(() => {})
		.finally(() => {
			loading = null;
		});
	return loading;
};

/** A workspace model is priced by its own id first, then by its base model (as the backend does). */
export const priceOf = (list: ModelPriceList | null, model: any): ModelPriceSummary | undefined => {
	if (!list?.enabled || !model) return undefined;
	return list.prices[model.id] ?? list.prices[model.info?.base_model_id ?? ''];
};

/** A USD amount without the noise of floating point. */
export const usdAmount = (amount: number) => Number(amount.toPrecision(3));

/** What a menu shows next to an image model; empty when there is nothing to show. */
export const imagePriceLabel = (
	list: ModelPriceList | null,
	modelId: string | undefined,
	t: (key: string, values?: Record<string, unknown>) => string
) => {
	if (!list?.enabled || !modelId) return '';
	const price = list.prices[modelId];
	// Without a price, a plan that counts requests still makes the image and any other refuses to.
	if (!price) return list.unit === 'requests' ? '' : t('No price');
	if (price.free) return t('Free');
	if (price.per_call === undefined) return t('Charged by tokens');
	const amount = usdAmount(price.per_call);
	return price.per_image
		? t('${{amount}} / image', { amount })
		: t('${{amount}} / call', { amount });
};

export const isFreeModel = (model: any) => !!priceOf(get(modelPrices), model)?.free;
