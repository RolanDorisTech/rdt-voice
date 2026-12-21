/// <reference types="vite/client" />
import englishCatalog from "./locales/en.json";
import { buildLocaleMatcherIndex, findLocaleMatch, type LocaleMessageMatch, type LocaleMatcherIndex } from "./localization_matcher";
/** Native RDT Connect localization runtime.
 *
 * Translates existing user-facing DOM strings from the frozen English catalog,
 * including interpolated messages, accessible attributes, and rich messages
 * marked with data-l10n-rich. It deliberately never evaluates translated HTML.
 */
type LocaleCatalog = {
  _meta: { locale: string; languageName: string; direction: "ltr" | "rtl"; catalogVersion: number; source: string };
  messages: Record<string, string>;
};
type Match = LocaleMessageMatch;
type PassStats = { nodes: number; textNodes: number; attributes: number; exact: number; templates: number; candidates: number; chunks: number; maxChunkMs: number; passMs: number };
function emptyPassStats(): PassStats {
  return {
    nodes: 0,
    textNodes: 0,
    attributes: 0,
    exact: 0,
    templates: 0,
    candidates: 0,
    chunks: 0,
    maxChunkMs: 0,
    passMs: 0,
  };
}

type IndexStats = { messages: number; templates: number; buildMs: number; maxCandidateSetSize: number };

const PREFERENCE_KEY = "rdt_connect_app_language";
const LANGUAGE_ORDER = [
  "en", "zh-CN", "zh-TW", "fr", "es", "ko", "ja", "de", "th", "vi", "tl", "id", "hi", "ms", "pt", "ru", "it", "lo", "ar", "tr", "pl", "nl", "uk", "sv", "cs", "no",
];
const LANGUAGE_NAMES: Record<string, string> = {
  "en": "English", "zh-CN": "简体中文", "zh-TW": "繁體中文",
  "fr": "Français", "es": "Español", "ko": "한국어",
  "ja": "日本語", "de": "Deutsch", "th": "ไทย", "vi": "Tiếng Việt",
  "tl": "Filipino", "id": "Bahasa Indonesia", "hi": "हिन्दी",
  "ms": "Bahasa Melayu", "pt": "Português", "ru": "Русский",
  "it": "Italiano", "lo": "ລາວ", "ar": "العربية", "tr": "Türkçe",
  "pl": "Polski", "nl": "Nederlands", "uk": "Українська",
  "sv": "Svenska", "cs": "Čeština", "no": "Norsk",
};
const localeLoaders = import.meta.glob(["./locales/*.json", "!./locales/en.json"], {
  import: "default",
}) as Record<string, () => Promise<LocaleCatalog>>;
const catalogs = new Map<string, LocaleCatalog>([
  ["en", englishCatalog as LocaleCatalog],
]);
const english = catalogs.get("en");
if (!english || english._meta?.locale !== "en" || !english.messages) {
  throw new Error("RDT Connect English locale is missing or invalid.");
}

const matcherIndexes = new Map<string, LocaleMatcherIndex>();
const localeIndexStats = new Map<string, IndexStats>();
const originalText = new WeakMap<Text, string>();
const originalAttributes = new WeakMap<Element, Map<string, string>>();
const richOriginalSlots = new WeakMap<HTMLElement, Map<string, HTMLElement>>();
const richRenderedLocale = new WeakMap<HTMLElement, string>();
let activeLocale = "en";
let initialized = false;
let observer: MutationObserver | null = null;
let localizationTransitionActive = false;
let observerRecordsTotal = 0;
let deferredMutationOverflow = false;
const deferredMutationRecords: MutationRecord[] = [];
let mutationDrainPromise: Promise<void> | null = null;
const internalTextWrites = new WeakMap<Text, string>();
const internalAttributeWrites = new WeakMap<Element, Map<string, string>>();
const recentLocaleSwitches: Record<string, unknown>[] = [];

function buildIndex(locale: string): void {
  if (matcherIndexes.has(locale)) return;
  const catalog = catalogs.get(locale);
  if (!catalog) return;

  const started = performance.now();
  const index = buildLocaleMatcherIndex(catalog.messages);
  matcherIndexes.set(locale, index);
  localeIndexStats.set(locale, {
    messages: index.messageCount,
    templates: index.templateCount,
    maxCandidateSetSize: index.maxCandidateSetSize,
    buildMs: performance.now() - started,
  });
}

const pendingLocaleLoads = new Map<string, Promise<void>>();
async function loadLocaleCatalog(locale: string): Promise<boolean> {
  if (!LANGUAGE_ORDER.includes(locale)) return false;
  if (catalogs.has(locale)) {
    buildIndex(locale);
    return true;
  }
  const path = `./locales/${locale}.json`;
  const loader = localeLoaders[path];
  if (!loader) return false;
  let pending = pendingLocaleLoads.get(locale);
  if (!pending) {
    pending = loader().then((catalog) => {
      if (!catalog || catalog._meta?.locale !== locale || !catalog.messages) {
        throw new Error(`Invalid RDT Connect locale catalog: ${locale}`);
      }
      catalogs.set(locale, catalog);
      buildIndex(locale);
    }).finally(() => pendingLocaleLoads.delete(locale));
    pendingLocaleLoads.set(locale, pending);
  }
  await pending;
  return true;
}

function findMatch(locale: string, value: string, stats?: PassStats): Match | null {
  buildIndex(locale);
  const index = matcherIndexes.get(locale);
  if (!index) return null;
  const result = findLocaleMatch(index, value);
  if (stats) {
    stats.candidates += result.candidateVisits;
    if (result.kind === "exact") stats.exact++;
    else if (result.kind === "template") stats.templates++;
  }
  return result.match;
}

function interpolate(template: string, params: Match["params"]): string {
  return template.replace(/\{([A-Za-z][A-Za-z0-9_]*)\}/g, (token, name: string) =>
    Object.prototype.hasOwnProperty.call(params, name) ? params[name] : token
  );
}

function translatedFromMatch(match: Match, targetLocale: string): string | null {
  const template = catalogs.get(targetLocale)?.messages[match.key];
  return typeof template === "string" ? interpolate(template, match.params) : null;
}

type Translation = { value: string; source: string; matched: boolean };

function translateRaw(
  value: string,
  targetLocale: string,
  sourceHint?: string,
  knownEnglishMatch?: Match | null,
  stats?: PassStats,
): Translation {
  if (!value) return { value, source: sourceHint ?? value, matched: false };
  const source = sourceHint ?? value;
  const englishMatch = knownEnglishMatch === undefined
    ? findMatch("en", source, stats)
    : knownEnglishMatch;

  if (englishMatch) {
    return {
      value: translatedFromMatch(englishMatch, targetLocale) ?? source,
      source,
      matched: true,
    };
  }

  if (activeLocale !== "en") {
    const previousMatch = findMatch(activeLocale, value, stats);
    if (previousMatch) {
      return {
        value: translatedFromMatch(previousMatch, targetLocale) ?? value,
        source: interpolate(english!.messages[previousMatch.key] ?? source, previousMatch.params),
        matched: true,
      };
    }
  }

  return { value, source, matched: false };
}

function shouldIgnoreElement(element: Element | null): boolean {
  return !!element?.closest('[data-l10n-ignore], #app-language');
}
function inRichMessage(element: Element | null): boolean {
  return !!element?.closest("[data-l10n-rich]");
}
function localizeKeyedText(element: Element, targetLocale: string, stats?: PassStats): boolean {
  if (element.childElementCount > 0) return false;
  const key = element.getAttribute("data-l10n-key");
  if (!key) return false;
  const raw = element.textContent ?? "";
  const parts = splitWhitespace(raw);
  if (!parts.core) return false;

  let sourceMatch = findMatch("en", parts.core, stats);
  if (sourceMatch?.key !== key && activeLocale !== "en") {
    const previous = findMatch(activeLocale, parts.core, stats);
    sourceMatch = previous?.key === key ? previous : null;
  }
  const params = sourceMatch?.key === key ? sourceMatch.params : {};
  const template = catalogs.get(targetLocale)?.messages[key] ?? english!.messages[key];
  if (typeof template !== "string") return false;
  const next = parts.leading + interpolate(template, params) + parts.trailing;
  if (next !== raw) element.textContent = next;
  return true;
}
function splitWhitespace(value: string): { leading: string; core: string; trailing: string } {
  const leadingLength = value.length - value.trimStart().length;
  const trailingLength = value.length - value.trimEnd().length;
  const coreEnd = Math.max(leadingLength, value.length - trailingLength);
  return {
    leading: value.slice(0, leadingLength),
    core: value.slice(leadingLength, coreEnd),
    trailing: value.slice(coreEnd),
  };
}
function localizeTextNode(node: Text, targetLocale: string, stats?: PassStats): void {
  if (!node.parentElement || shouldIgnoreElement(node.parentElement) || inRichMessage(node.parentElement)) return;
  const raw = node.nodeValue ?? "";
  const parts = splitWhitespace(raw);
  if (!parts.core) return;

  const priorOriginal = originalText.get(node);
  const source = priorOriginal ?? parts.core;
  const englishMatch = findMatch("en", source, stats);
  const result = translateRaw(parts.core, targetLocale, source, englishMatch, stats);

  if (result.value !== parts.core) {
    originalText.set(node, result.source);
    const next = parts.leading + result.value + parts.trailing;
    internalTextWrites.set(node, next);
    node.nodeValue = next;
  } else if (result.matched || priorOriginal !== undefined) {
    originalText.set(node, result.source);
  }
}
const TRANSLATABLE_ATTRIBUTES = ["title", "aria-label", "aria-description", "aria-roledescription", "placeholder", "alt", "data-tooltip"];
function localizeAttribute(element: Element, name: string, targetLocale: string, stats?: PassStats): void {
  if (shouldIgnoreElement(element) || name === "data-l10n-rich") return;
  const raw = element.getAttribute(name);
  if (raw === null || !raw.trim()) return;

  let byName = originalAttributes.get(element);
  if (!byName) {
    byName = new Map<string, string>();
    originalAttributes.set(element, byName);
  }
  const prior = byName.get(name);
  const source = prior ?? raw;
  const englishMatch = findMatch("en", source, stats);
  const result = translateRaw(raw, targetLocale, source, englishMatch, stats);

  if (result.value !== raw) {
    byName.set(name, result.source);
    let writes = internalAttributeWrites.get(element);
    if (!writes) {
      writes = new Map<string, string>();
      internalAttributeWrites.set(element, writes);
    }
    writes.set(name, result.value);
    element.setAttribute(name, result.value);
  } else if (result.matched || prior !== undefined) {
    byName.set(name, result.source);
  }
}
function processLocalizationNode(node: Node, targetLocale: string, stats?: PassStats): Node[] {
  if (stats) stats.nodes++;
  if (node.nodeType === Node.TEXT_NODE) {
    if (stats) stats.textNodes++;
    localizeTextNode(node as Text, targetLocale, stats);
    return [];
  }
  if (node.nodeType === Node.DOCUMENT_FRAGMENT_NODE) return Array.from(node.childNodes);
  if (!(node instanceof Element) || shouldIgnoreElement(node)) return [];

  for (const name of TRANSLATABLE_ATTRIBUTES) {
    if (node.hasAttribute(name)) {
      if (stats) stats.attributes++;
      localizeAttribute(node, name, targetLocale, stats);
    }
  }
  if (node instanceof HTMLElement && node.hasAttribute("data-l10n-rich")) {
    return renderRichMessage(node, targetLocale);
  }
  if (localizeKeyedText(node, targetLocale, stats)) return [];
  return Array.from(node.childNodes);
}


function renderRichMessage(element: HTMLElement, targetLocale: string): Node[] {
  const key = element.getAttribute("data-l10n-rich");
  if (!key) return [];

  const renderIdentity = JSON.stringify([targetLocale, key]);
  if (richRenderedLocale.get(element) === renderIdentity) return [];

  const template = catalogs.get(targetLocale)?.messages[key] ?? english!.messages[key];
  if (typeof template !== "string") return [];

  let slots = richOriginalSlots.get(element);
  if (!slots) {
    slots = new Map<string, HTMLElement>();
    for (const slot of Array.from(element.querySelectorAll<HTMLElement>("[data-l10n-slot]"))) {
      const name = slot.getAttribute("data-l10n-slot");
      if (name && !slots.has(name)) slots.set(name, slot.cloneNode(true) as HTMLElement);
    }
    richOriginalSlots.set(element, slots);
  }

  const fragment = document.createDocumentFragment();
  const localizedSlots: Node[] = [];
  const token = /\{([A-Za-z][A-Za-z0-9_]*)\}/g;
  let cursor = 0;
  let match: RegExpExecArray | null;

  while ((match = token.exec(template)) !== null) {
    if (match.index > cursor) {
      fragment.appendChild(document.createTextNode(template.slice(cursor, match.index)));
    }

    const slot = slots.get(match[1]);
    if (slot) {
      const clone = slot.cloneNode(true) as HTMLElement;
      localizedSlots.push(clone);
      fragment.appendChild(clone);
    } else {
      fragment.appendChild(document.createTextNode(match[0]));
    }
    cursor = match.index + match[0].length;
  }

  if (cursor < template.length) {
    fragment.appendChild(document.createTextNode(template.slice(cursor)));
  }

  element.replaceChildren(fragment);
  richRenderedLocale.set(element, renderIdentity);
  return localizedSlots;
}
function yieldToBrowser(): Promise<void> {
  return new Promise((resolve) => {
    let settled = false;
    let frame = 0;
    let timeout = 0;
    const finish = () => {
      if (settled) return;
      settled = true;
      if (timeout) window.clearTimeout(timeout);
      resolve();
    };
    frame = window.requestAnimationFrame(finish);
    timeout = window.setTimeout(() => {
      if (frame) window.cancelAnimationFrame(frame);
      finish();
    }, 60);
  });
}

async function localizeDocument(
  targetLocale: string,
  requestVersion?: number,
): Promise<{ stats: PassStats; completed: boolean }> {
  const started = performance.now();
  const stats = emptyPassStats();
  const select = document.getElementById("app-language") as HTMLSelectElement | null;
  if (select && select.options.length) select.value = targetLocale;
  document.documentElement.lang = targetLocale;
  document.documentElement.dir = catalogs.get(targetLocale)?._meta.direction ?? "ltr";

  const roots = [
    ...(document.body ? Array.from(document.body.childNodes) : []),
    ...(document.head ? Array.from(document.head.childNodes) : []),
  ];
  const stack: Node[] = roots.reverse();
  let chunkStarted = performance.now();
  let chunkNodes = 0;
  let completed = true;

  while (stack.length) {
    if (requestVersion !== undefined && requestVersion !== localeRequestVersion) {
      completed = false;
      break;
    }
    const children = processLocalizationNode(stack.pop()!, targetLocale, stats);
    for (let i = children.length - 1; i >= 0; i--) stack.push(children[i]);
    chunkNodes++;

    const elapsed = performance.now() - chunkStarted;
    if (chunkNodes >= 180 || elapsed >= 8) {
      stats.chunks++;
      stats.maxChunkMs = Math.max(stats.maxChunkMs, elapsed);
      await yieldToBrowser();
      chunkStarted = performance.now();
      chunkNodes = 0;
    }
  }

  if (chunkNodes) {
    stats.chunks++;
    stats.maxChunkMs = Math.max(stats.maxChunkMs, performance.now() - chunkStarted);
  }
  stats.passMs = performance.now() - started;
  return { stats, completed };
}

function enqueueDeferredMutationRecords(records: MutationRecord[]): void {
  if (!records.length || deferredMutationOverflow) return;

  if (deferredMutationRecords.length + records.length <= 5000) {
    deferredMutationRecords.push(...records);
  } else {
    deferredMutationOverflow = true;
    deferredMutationRecords.length = 0;
  }
}

async function applyMutationRecordsChunked(
  records: MutationRecord[],
  locale: string,
  requestVersion: number,
): Promise<boolean> {
  const stack: Node[] = [];
  let recordIndex = 0;
  let chunkWork = 0;
  let chunkStarted = performance.now();

  while (recordIndex < records.length || stack.length) {
    if (requestVersion !== localeRequestVersion) return false;

    if (stack.length) {
      const children = processLocalizationNode(stack.pop()!, locale);
      for (let i = children.length - 1; i >= 0; i--) {
        stack.push(children[i]);
      }
    } else {
      const record = records[recordIndex++];
      const target = record.target instanceof Element
        ? record.target
        : record.target.parentElement;

      // A changed rich-message key rerenders its owner. Descendant changes
      // remain controlled by that owner's rich-message template.
      if (
        record.type === "attributes" &&
        record.attributeName === "data-l10n-rich" &&
        record.target instanceof HTMLElement &&
        !shouldIgnoreElement(record.target) &&
        !record.target.parentElement?.closest("[data-l10n-rich]")
      ) {
        stack.push(record.target);
      } else if (shouldIgnoreElement(target) || inRichMessage(target)) {
        // Rich-message descendants are controlled by their owning template.
      } else if (record.type === "characterData" && record.target instanceof Text) {
        const expected = internalTextWrites.get(record.target);

        if (expected !== undefined) {
          internalTextWrites.delete(record.target);
          if (record.target.nodeValue !== expected) {
            localizeTextNode(record.target, locale);
          }
        } else {
          localizeTextNode(record.target, locale);
        }
      } else if (
        record.type === "attributes" &&
        record.target instanceof Element &&
        record.attributeName &&
        TRANSLATABLE_ATTRIBUTES.includes(record.attributeName)
      ) {
        const writes = internalAttributeWrites.get(record.target);
        const expected = writes?.get(record.attributeName);

        if (expected !== undefined) {
          writes!.delete(record.attributeName);
          if (record.target.getAttribute(record.attributeName) !== expected) {
            localizeAttribute(record.target, record.attributeName, locale);
          }
        } else {
          localizeAttribute(record.target, record.attributeName, locale);
        }
      } else if (record.type === "childList") {
        for (let i = record.addedNodes.length - 1; i >= 0; i--) {
          const added = record.addedNodes.item(i);
          if (added) stack.push(added);
        }
      } else if (
        record.type === "attributes" &&
        record.target instanceof HTMLElement &&
        record.attributeName === "data-l10n-key"
      ) {
        stack.push(record.target);
      }
    }

    chunkWork++;
    const elapsed = performance.now() - chunkStarted;

    if (chunkWork >= 180 || elapsed >= 8) {
      await yieldToBrowser();
      if (requestVersion !== localeRequestVersion) return false;
      chunkWork = 0;
      chunkStarted = performance.now();
    }
  }

  return true;
}

async function drainDeferredMutationRecords(requestVersion: number): Promise<boolean> {
  let completed = true;

  try {
    while (requestVersion === localeRequestVersion) {
      if (deferredMutationOverflow) {
        // A full, chunked document pass recovers from bounded-queue overflow.
        deferredMutationOverflow = false;
        deferredMutationRecords.length = 0;

        const result = await localizeDocument(activeLocale, requestVersion);
        if (!result.completed) {
          completed = false;
          break;
        }
        continue;
      }

      const records = deferredMutationRecords.splice(0);
      if (!records.length) break;

      const result = await applyMutationRecordsChunked(
        records,
        activeLocale,
        requestVersion,
      );
      if (!result) {
        // A newer locale pass covers the current document state.
        completed = false;
        break;
      }
    }

    if (requestVersion !== localeRequestVersion) completed = false;
  } catch (error) {
    completed = false;
    deferredMutationOverflow = true;
    deferredMutationRecords.length = 0;
    console.warn("RDT Connect dynamic localization pass failed.", error);
  } finally {
    if (requestVersion === localeRequestVersion) {
      localizationTransitionActive = false;
    }
  }

  return completed;
}

function flushDeferredMutationRecords(): void {
  if (localizationTransitionActive || mutationDrainPromise) return;
  if (!deferredMutationOverflow && !deferredMutationRecords.length) return;

  localizationTransitionActive = true;
  const requestVersion = localeRequestVersion;

  let task: Promise<void>;
  task = drainDeferredMutationRecords(requestVersion).then((completed) => {
    if (mutationDrainPromise === task) mutationDrainPromise = null;

    // A newer locale pass may have finished before this older drain yielded.
    // In that case, resume queued mutations using the now-current locale.
    const pending = deferredMutationOverflow || deferredMutationRecords.length > 0;
    if (
      pending &&
      !localizationTransitionActive &&
      (completed || requestVersion !== localeRequestVersion)
    ) {
      flushDeferredMutationRecords();
    }
  });

  mutationDrainPromise = task;
}
function detectSystemLocale(): string {
  const candidates = [...(Array.isArray(navigator.languages) ? navigator.languages : []), navigator.language || ""];
  for (const raw of candidates) {
    const tag = String(raw).trim().replace(/_/g, "-").toLowerCase();
    if (!tag) continue;
    if (tag === "zh" || tag.startsWith("zh-")) {
      if (/(?:^|-)hant(?:-|$)/.test(tag) || /^zh-(?:tw|hk|mo)(?:-|$)/.test(tag)) return "zh-TW";
      return "zh-CN";
    }
    const exact = LANGUAGE_ORDER.find((code) => code.toLowerCase() === tag);
    if (exact) return exact;
    const base = tag.split("-")[0];
    const normalized = ({ fil: "tl", nb: "no", nn: "no" } as Record<string, string>)[base] || base;
    const match = LANGUAGE_ORDER.find((code) => code.toLowerCase() === normalized);
    if (match) return match;
  }
  return "en";
}

function populateLanguageSelect(): void {
  const select = document.getElementById("app-language") as HTMLSelectElement | null;
  if (!select) return;
  select.replaceChildren();
  for (const code of LANGUAGE_ORDER) {
    const option = document.createElement("option");
    option.value = code;
    option.textContent = LANGUAGE_NAMES[code] || code;
    select.appendChild(option);
  }
}

let initializationPromise: Promise<string> | null = null;
let localeRequestVersion = 0;


function recordLocaleSwitch(record: Record<string, unknown>): void {
  recentLocaleSwitches.push(record);
  if (recentLocaleSwitches.length > 12) recentLocaleSwitches.shift();
}

async function drainInitialLocalizationMutations(requestVersion: number): Promise<boolean> {
  while (requestVersion === localeRequestVersion) {
    // Include records not yet delivered to the MutationObserver callback.
    const pending = observer?.takeRecords() ?? [];
    if (pending.length) {
      observerRecordsTotal += pending.length;
      enqueueDeferredMutationRecords(pending);
    }

    if (deferredMutationOverflow) {
      // A full chunked pass recovers from bounded-queue overflow.
      deferredMutationOverflow = false;
      deferredMutationRecords.length = 0;
      const recovery = await localizeDocument(activeLocale, requestVersion);
      if (!recovery.completed) return false;
      continue;
    }

    const records = deferredMutationRecords.splice(0);
    if (!records.length) return requestVersion === localeRequestVersion;

    const completed = await applyMutationRecordsChunked(
      records,
      activeLocale,
      requestVersion,
    );
    if (!completed) return false;
  }

  return false;
}

export function initializeLocalization(): Promise<string> {
  if (initialized) return Promise.resolve(activeLocale);
  if (initializationPromise) return initializationPromise;
  initializationPromise = (async () => {
    // A nonzero generation means setActiveLocale() is already waiting for
    // initialization. Let that request perform the first full-document pass.
    const startupGeneration = localeRequestVersion;
    const initialLocalePassNeeded = startupGeneration === 0;

    populateLanguageSelect();
    let saved = "";
    try { saved = localStorage.getItem(PREFERENCE_KEY) || ""; } catch { /* Storage is optional. */ }
    let selected = LANGUAGE_ORDER.includes(saved) ? saved : detectSystemLocale();
    try {
      if (!await loadLocaleCatalog(selected)) selected = "en";
    } catch (error) {
      console.warn(`Could not load locale ${selected}; using English.`, error);
      selected = "en";
    }

    activeLocale = selected;

    // Observe before the first yielding localization pass. Mutations made
    // during its DOM snapshot walk are queued and localized before init ends.
    localizationTransitionActive = true;
    observer = new MutationObserver((records) => {
      observerRecordsTotal += records.length;
      enqueueDeferredMutationRecords(records);
      if (!localizationTransitionActive) flushDeferredMutationRecords();
    });
    observer.observe(document.documentElement, {
      subtree: true,
      childList: true,
      characterData: true,
      attributes: true,
      attributeFilter: [...TRANSLATABLE_ATTRIBUTES, "data-l10n-rich", "data-l10n-key"],
    });

    let startupCompleted = false;
    if (initialLocalePassNeeded && startupGeneration === localeRequestVersion) {
      const initial = await localizeDocument(activeLocale, startupGeneration);
      if (initial.completed && startupGeneration === localeRequestVersion) {
        startupCompleted = await drainInitialLocalizationMutations(startupGeneration);
      }
    }

    // Keep transition ownership when a setActiveLocale() request superseded
    // startup. That request is awaiting this promise and will perform a
    // complete pass for its own generation before releasing the transition.
    if (startupCompleted && startupGeneration === localeRequestVersion) {
      localizationTransitionActive = false;
    } else if (startupGeneration === localeRequestVersion) {
      localizationTransitionActive = false;
      flushDeferredMutationRecords();
    }

    initialized = true;
    return activeLocale;
  })();
  return initializationPromise;
}
export async function setActiveLocale(locale: string, persist = false): Promise<string> {
  const requestVersion = ++localeRequestVersion;
  const requestedLocale = locale;
  const normalized = LANGUAGE_ORDER.includes(locale) ? locale : "en";
  await initializeLocalization();

  const previousLocale = activeLocale;
  const loadStarted = performance.now();
  const observerStart = observerRecordsTotal;
  let loaded = false;
  let errorClass: string | null = null;

  try {
    loaded = await loadLocaleCatalog(normalized);
  } catch (error) {
    errorClass = error instanceof Error ? error.name : typeof error;
    console.warn(`Could not switch to locale ${normalized}; using English.`);
  }

  const catalogLoadMs = performance.now() - loadStarted;
  const target = loaded ? normalized : "en";
  const indexStats = localeIndexStats.get(target);

  if (requestVersion !== localeRequestVersion) {
    recordLocaleSwitch({
      at: new Date().toISOString(), generation: requestVersion,
      previousLocale, requestedLocale, targetLocale: target,
      catalogLoaded: loaded, catalogLoadMs,
      indexBuildMs: indexStats?.buildMs ?? 0,
      messages: indexStats?.messages ?? 0, templates: indexStats?.templates ?? 0,
      nodes: 0, chunks: 0, passMs: 0,
      observerRecords: observerRecordsTotal - observerStart,
      superseded: true, outcome: "superseded-before-localization", errorClass,
    });
    return activeLocale;
  }

  localizationTransitionActive = true;
  let stats = emptyPassStats();
  let outcome = loaded ? "success" : "english-fallback";
  let superseded = false;

  try {
    const result = await localizeDocument(target, requestVersion);
    stats = result.stats;
    if (!result.completed || requestVersion !== localeRequestVersion) {
      outcome = "superseded-during-localization";
      superseded = true;
      return activeLocale;
    }

    activeLocale = target;
    if (persist) {
      try { localStorage.setItem(PREFERENCE_KEY, target); } catch { /* optional */ }
    }
    const select = document.getElementById("app-language") as HTMLSelectElement | null;
    if (select) select.value = target;
    window.dispatchEvent(new CustomEvent("rdt-connect-language-changed", { detail: { locale: target } }));
    return target;
  } catch (error) {
    outcome = "failed";
    errorClass = error instanceof Error ? error.name : typeof error;
    throw error;
  } finally {
    if (requestVersion === localeRequestVersion) {
      localizationTransitionActive = false;
      flushDeferredMutationRecords();
    }
    const index = localeIndexStats.get(target);
    recordLocaleSwitch({
      at: new Date().toISOString(), generation: requestVersion,
      previousLocale, requestedLocale, targetLocale: target,
      catalogLoaded: loaded, catalogLoadMs,
      indexBuildMs: index?.buildMs ?? 0,
      messages: index?.messages ?? 0, templates: index?.templates ?? 0,
      maxCandidateSetSize: index?.maxCandidateSetSize ?? 0,
      nodes: stats.nodes, textNodes: stats.textNodes, attributes: stats.attributes,
      exactMatches: stats.exact, templateMatches: stats.templates,
      candidateVisits: stats.candidates, chunks: stats.chunks,
      maxChunkMs: Number(stats.maxChunkMs.toFixed(2)),
      passMs: Number(stats.passMs.toFixed(2)),
      observerRecords: observerRecordsTotal - observerStart,
      superseded, outcome, errorClass,
    });
  }
}

export function getLocalizationDiagnostics(): string {
  return JSON.stringify({
    schema: "rdt-connect-native-localization-diagnostics-v1",
    observerRecordsTotal,
    deferredObserverRecords: deferredMutationRecords.length,
    loadedIndexes: Array.from(localeIndexStats.entries()).map(([locale, stats]) => ({ locale, ...stats })),
    recentSwitches: recentLocaleSwitches,
    privacy: {
      excludesDomText: true,
      excludesAttributes: true,
      excludesAudioAndTranscripts: true,
      excludesUrlsAndPairingSecrets: true,
    },
  }, null, 2);
}

export function getActiveLocale(): string { return activeLocale; }
export function getLocaleChoices(): Array<{ code: string; languageName: string }> {
  return LANGUAGE_ORDER.map((code) => ({ code, languageName: LANGUAGE_NAMES[code] || code }));
}

export function translateKey(key: string, params: Record<string, string | number> = {}, locale = activeLocale): string {
  const template = catalogs.get(locale)?.messages[key] ?? english!.messages[key] ?? key;
  return template.replace(/\{([A-Za-z][A-Za-z0-9_]*)\}/g, (whole, name: string) => name in params ? String(params[name]) : whole);
}
