// i18next-parser.config.ts
import languages from './src/lib/i18n/locales/languages.json';

// Intl gives a made-up locale (dg-DG) the plural rules of the machine's own language, so a Chinese
// system writes no _one keys for it and CI's English one does, failing its clean-tree check.
// English rules make every machine write what CI writes.
const { PluralRules } = Intl;
Intl.PluralRules = class extends PluralRules {
	constructor(locales?: string | string[], options?: Intl.PluralRulesOptions) {
		super(PluralRules.supportedLocalesOf(locales ?? []).length ? locales : 'en', options);
	}
} as typeof Intl.PluralRules;

export default {
	contextSeparator: '_',
	createOldCatalogs: false,
	defaultNamespace: 'translation',
	defaultValue: '',
	indentation: 2,
	keepRemoved: false,
	keySeparator: false,
	lexers: {
		svelte: ['JavascriptLexer'],
		js: ['JavascriptLexer'],
		ts: ['JavascriptLexer'],

		default: ['JavascriptLexer']
	},
	lineEnding: 'auto',
	locales: languages.map(({ code }) => code),
	namespaceSeparator: false,
	output: 'src/lib/i18n/locales/$LOCALE/$NAMESPACE.json',
	pluralSeparator: '_',
	input: 'src/**/*.{js,ts,svelte}',
	sort: true,
	verbose: true,
	failOnWarnings: false,
	failOnUpdate: false,
	customValueTemplate: null,
	resetDefaultValueLocale: null,
	i18nextOptions: null,
	yamlOptions: null
};
