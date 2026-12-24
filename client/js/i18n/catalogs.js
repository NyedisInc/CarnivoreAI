import en, { intlLocale as enIntlLocale } from './catalog.en.js';
import { pseudoCatalog, PSEUDO_LOCALE } from './pseudo.js';

export const DEFAULT_LOCALE = 'en';

let pseudoMessages = null;

export const CATALOGS = {
    en: { messages: en, intl: enIntlLocale },
    [PSEUDO_LOCALE]: {
        get messages() {
            pseudoMessages = pseudoMessages || pseudoCatalog(en);
            return pseudoMessages;
        },
        intl: enIntlLocale,
    },
};

export function availableLocales() {
    return Object.keys(CATALOGS);
}

/* the plugin's own */
export function registerFragment(pluginId, messages) {
    const prefix = 'cplug.' + pluginId + '.';
    const base = CATALOGS[DEFAULT_LOCALE].messages;
    const fresh = {};
    for (const key of Object.keys(messages || {})) {
        if (!key.startsWith(prefix)) {
            throw new Error('[i18n] ' + pluginId + ' plugin slice carries a key outside ' + prefix + ': ' + key);
        }
        if (Object.prototype.hasOwnProperty.call(base, key)) {
            if (JSON.stringify(base[key]) !== JSON.stringify(messages[key])) {
                throw new Error('[i18n] ' + pluginId + ' plugin slice redefines an existing key: ' + key);
            }
            continue;
        }
        fresh[key] = messages[key];
    }
    Object.assign(base, fresh);
    if (pseudoMessages) Object.assign(pseudoMessages, pseudoCatalog(fresh));
    return Object.keys(fresh).length;
}
