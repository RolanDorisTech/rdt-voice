export type LocaleMessageMatch = {
  key: string;
  params: Record<string, string>;
};

export type LocaleMatchKind = "exact" | "template" | "none";

export type LocaleMatchResult = {
  kind: LocaleMatchKind;
  match: LocaleMessageMatch | null;
  candidateVisits: number;
};

export type LocaleMatcherIndex = Readonly<{
  messageCount: number;
  templateCount: number;
  ambiguousTemplateCount: number;
  maxCandidateSetSize: number;
}>;

type TemplateMatcher = {
  key: string;
  literals: string[];
  names: string[];
  prefix: string;
  literalLength: number;
  order: number;
  ambiguous: boolean;
};

type MatcherInternals = {
  exactMessages: Map<string, LocaleMessageMatch>;
  templateBuckets: Map<string, TemplateMatcher[]>;
  unanchoredTemplates: TemplateMatcher[];
};

const matcherInternals = new WeakMap<LocaleMatcherIndex, MatcherInternals>();
const PREFIX_LIMIT = 8;
const MAX_MATCH_STATES = 256;
const MAX_DELIMITER_ATTEMPTS = 128;

function collectCandidates(
  internals: MatcherInternals,
  value: string,
): TemplateMatcher[] {
  const candidates = [...internals.unanchoredTemplates];

  for (let length = 1; length <= PREFIX_LIMIT && length <= value.length; length++) {
    const bucket = internals.templateBuckets.get(value.slice(0, length));
    if (bucket) candidates.push(...bucket);
  }

  candidates.sort((left, right) =>
    right.literalLength - left.literalLength ||
    left.names.length - right.names.length ||
    left.order - right.order
  );

  return candidates;
}

function compileTemplate(
  key: string,
  value: string,
  order: number,
): TemplateMatcher | null {
  const tokenPattern = /\{([A-Za-z][A-Za-z0-9_]*)\}/g;
  const tokens = [...value.matchAll(tokenPattern)];
  if (!tokens.length) return null;

  const literals: string[] = [];
  const names: string[] = [];
  let cursor = 0;

  for (const token of tokens) {
    const tokenIndex = token.index;
    if (tokenIndex === undefined) {
      throw new Error(`Invalid placeholder index in locale message ${key}.`);
    }

    literals.push(value.slice(cursor, tokenIndex));
    names.push(token[1]);
    cursor = tokenIndex + token[0].length;
  }

  literals.push(value.slice(cursor));

  return {
    key,
    literals,
    names,
    prefix: literals[0].slice(0, PREFIX_LIMIT),
    literalLength: literals.reduce((total, literal) => total + literal.length, 0),
    order,
    // Adjacent placeholders have no recoverable boundary in rendered text.
    // Never guess a split: such a template is intentionally non-reversible.
    ambiguous: names.some(
      (_, index) => index < names.length - 1 && literals[index + 1] === "",
    ),
  };
}

function matchTemplate(
  value: string,
  candidate: TemplateMatcher,
): Record<string, string> | null {
  let visitedStates = 0;

  function visit(
    placeholderIndex: number,
    cursor: number,
    priorParams: Record<string, string>,
  ): Record<string, string> | null {
    visitedStates++;
    if (visitedStates > MAX_MATCH_STATES) return null;

    const leadingLiteral = candidate.literals[placeholderIndex];
    if (!value.startsWith(leadingLiteral, cursor)) return null;

    const captureStart = cursor + leadingLiteral.length;
    const trailingLiteral = candidate.literals[placeholderIndex + 1];
    const name = candidate.names[placeholderIndex];
    const isLast = placeholderIndex === candidate.names.length - 1;

    function tryCapture(captureEnd: number): Record<string, string> | null {
      if (captureEnd < captureStart) return null;

      const captured = value.slice(captureStart, captureEnd);
      if (
        Object.prototype.hasOwnProperty.call(priorParams, name) &&
        priorParams[name] !== captured
      ) {
        return null;
      }

      const nextParams = Object.assign(
        Object.create(null) as Record<string, string>,
        priorParams,
      );
      nextParams[name] = captured;

      if (isLast) {
        const finalEnd = captureEnd + trailingLiteral.length;
        if (
          finalEnd !== value.length ||
          !value.startsWith(trailingLiteral, captureEnd)
        ) {
          return null;
        }
        return nextParams;
      }

      return visit(placeholderIndex + 1, captureEnd, nextParams);
    }

    if (isLast) {
      const captureEnd = trailingLiteral.length
        ? value.length - trailingLiteral.length
        : value.length;
      if (captureEnd < captureStart) return null;
      return tryCapture(captureEnd);
    }

    // Adjacent placeholders have no intrinsic separator. Give earlier
    // adjacent placeholders an empty value deterministically.
    if (!trailingLiteral.length) return tryCapture(captureStart);

    let searchFrom = captureStart;
    let attempts = 0;

    while (attempts < MAX_DELIMITER_ATTEMPTS) {
      const captureEnd = value.indexOf(trailingLiteral, searchFrom);
      if (captureEnd < 0) break;

      attempts++;
      const result = tryCapture(captureEnd);
      if (result) return result;

      // Try a later delimiter occurrence when a parameter itself contains
      // the delimiter text. The bounded attempt count prevents unbounded
      // backtracking on adversarial input.
      searchFrom = captureEnd + 1;
    }

    return null;
  }

  return visit(0, 0, Object.create(null) as Record<string, string>);
}

export function buildLocaleMatcherIndex(
  messages: Record<string, string>,
): LocaleMatcherIndex {
  if (!messages || typeof messages !== "object" || Array.isArray(messages)) {
    throw new TypeError("Locale messages must be a string-keyed message object.");
  }

  const exactMessages = new Map<string, LocaleMessageMatch>();
  const templateBuckets = new Map<string, TemplateMatcher[]>();
  const unanchoredTemplates: TemplateMatcher[] = [];
  const templates: TemplateMatcher[] = [];
  let ambiguousTemplateCount = 0;
  const entries = Object.entries(messages);

  for (let order = 0; order < entries.length; order++) {
    const [key, value] = entries[order];

    if (typeof value !== "string") {
      throw new TypeError(`Locale message ${key} must be a string.`);
    }

    const compiled = compileTemplate(key, value.trim(), order);

    if (!compiled) {
      // Preserve deterministic first-key behavior for duplicate source text.
      if (!exactMessages.has(value.trim())) {
        exactMessages.set(value.trim(), {
          key,
          params: Object.create(null) as Record<string, string>,
        });
      }
      continue;
    }

    templates.push(compiled);

    if (compiled.ambiguous) {
      ambiguousTemplateCount++;
      continue;
    }

    if (!compiled.prefix) {
      unanchoredTemplates.push(compiled);
    } else {
      const bucket = templateBuckets.get(compiled.prefix) ?? [];
      bucket.push(compiled);
      templateBuckets.set(compiled.prefix, bucket);
    }
  }

  const internals: MatcherInternals = {
    exactMessages,
    templateBuckets,
    unanchoredTemplates,
  };

  let maxCandidateSetSize = unanchoredTemplates.length;
  for (const template of templates) {
    maxCandidateSetSize = Math.max(
      maxCandidateSetSize,
      collectCandidates(internals, template.prefix).length,
    );
  }

  const index: LocaleMatcherIndex = Object.freeze({
    messageCount: entries.length,
    templateCount: templates.length,
    ambiguousTemplateCount,
    maxCandidateSetSize,
  });

  matcherInternals.set(index, internals);
  return index;
}

export function findLocaleMatch(
  index: LocaleMatcherIndex,
  value: string,
): LocaleMatchResult {
  const internals = matcherInternals.get(index);
  if (!internals) {
    throw new TypeError("Matcher index was not created by buildLocaleMatcherIndex.");
  }

  if (typeof value !== "string") {
    return { kind: "none", match: null, candidateVisits: 0 };
  }

  const exact = internals.exactMessages.get(value);
  if (exact) {
    return { kind: "exact", match: exact, candidateVisits: 0 };
  }

  const candidates = collectCandidates(internals, value);
  let candidateVisits = 0;

  for (const candidate of candidates) {
    candidateVisits++;
    const params = matchTemplate(value, candidate);

    if (params) {
      return {
        kind: "template",
        match: { key: candidate.key, params },
        candidateVisits,
      };
    }
  }

  return { kind: "none", match: null, candidateVisits };
}
