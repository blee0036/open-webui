import type { ModelControl } from '$lib/apis';

// The built-in compaction threshold menu (backend utils/compaction_presets.py). Its option
// values are token counts; a pick sets the chat's compaction threshold.
export const COMPACTION_KEY = 'compact_token_threshold';

const DEFAULT_THRESHOLD = 80000;

const positive = (value: unknown) => {
	const number = Number(value);
	return Number.isFinite(number) && number > 0 ? number : null;
};

export type CompactionLimits = { threshold: number; cap: number };

/** The administrator's default threshold and cap, or null while compaction is off. */
export const compactionLimits = (
	features:
		| {
				enable_context_compaction?: boolean;
				context_compaction_token_threshold?: number | string | null;
				context_compaction_token_cap?: number | string | null;
		  }
		| undefined
): CompactionLimits | null => {
	if (!features?.enable_context_compaction) return null;
	const threshold = positive(features.context_compaction_token_threshold) ?? DEFAULT_THRESHOLD;
	return { threshold, cap: positive(features.context_compaction_token_cap) ?? threshold };
};

export const formatTokenCount = (tokens: number) =>
	tokens >= 1000 ? `${Math.round(tokens / 1000)}K` : String(tokens);

/** The compaction menu as it can be used now: hidden while compaction is off, no picks above the cap. */
export const usableCompactionControl = (
	control: ModelControl | undefined,
	limits: CompactionLimits | null
): ModelControl | null => {
	if (!control || !limits) return null;
	const options = Object.fromEntries(
		Object.entries(control.options).filter(([value]) => (positive(value) ?? Infinity) <= limits.cap)
	);
	return Object.keys(options).length ? { ...control, options } : null;
};

/** What "Default" means in the compaction menu: the model's default (252K for 1M models), else the administrator's threshold, capped. */
export const defaultCompactionThreshold = (
	control: Pick<ModelControl, 'default'> | undefined,
	limits: CompactionLimits
) => Math.min(positive(control?.default) ?? limits.threshold, limits.cap);

/** The threshold from this model's compaction menu (the pick, else its default), capped, or null without a menu. */
export const pickedCompactionThreshold = (
	model: { info?: { params?: { model_controls?: Record<string, ModelControl> } } } | undefined,
	picks: Record<string, unknown> | undefined,
	limits: CompactionLimits | null
) => {
	const control = model?.info?.params?.model_controls?.[COMPACTION_KEY];
	if (!limits || !control) return null;
	const pick = picks?.[COMPACTION_KEY];
	const picked = typeof pick === 'string' && pick in control.options ? positive(pick) : null;
	return picked === null
		? defaultCompactionThreshold(control, limits)
		: Math.min(picked, limits.cap);
};
