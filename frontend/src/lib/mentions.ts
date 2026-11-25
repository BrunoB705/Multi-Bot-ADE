const MENTION_REGEX = /(^|[^A-Za-z0-9._%+-])(@([a-zA-Z0-9][a-zA-Z0-9_-]{1,62}))\b/g;

export type MentionSegment =
  | { type: "text"; value: string }
  | { type: "mention"; value: string; slug: string };

/**
 * Splits a plain string into text and `@slug` mention segments.
 * If `knownSlugs` is provided (lowercased), only mentions matching a known agent slug are highlighted.
 */
export function parseMentionSegments(
  text: string,
  knownSlugs?: ReadonlySet<string>
): MentionSegment[] {
  if (!text.includes("@")) {
    return [{ type: "text", value: text }];
  }

  const segments: MentionSegment[] = [];
  let lastIndex = 0;
  MENTION_REGEX.lastIndex = 0;

  let match: RegExpExecArray | null;
  while ((match = MENTION_REGEX.exec(text)) !== null) {
    const prefix = match[1];
    const fullMention = match[2];
    const slug = match[3].toLowerCase();

    if (knownSlugs && !knownSlugs.has(slug)) {
      continue;
    }

    const mentionStart = match.index + prefix.length;
    if (mentionStart > lastIndex) {
      segments.push({ type: "text", value: text.slice(lastIndex, mentionStart) });
    }
    segments.push({ type: "mention", value: fullMention, slug });
    lastIndex = mentionStart + fullMention.length;
  }

  if (lastIndex < text.length) {
    segments.push({ type: "text", value: text.slice(lastIndex) });
  }

  return segments.length > 0 ? segments : [{ type: "text", value: text }];
}

/**
 * Extracts unique lowercased `@slug` mentions from a string in order of appearance.
 */
export function extractMentionedSlugs(
  text: string,
  knownSlugs?: ReadonlySet<string>
): string[] {
  if (!text.includes("@")) return [];
  const seen = new Set<string>();
  const ordered: string[] = [];
  MENTION_REGEX.lastIndex = 0;

  let match: RegExpExecArray | null;
  while ((match = MENTION_REGEX.exec(text)) !== null) {
    const slug = match[3].toLowerCase();
    if (knownSlugs && !knownSlugs.has(slug)) continue;
    if (!seen.has(slug)) {
      seen.add(slug);
      ordered.push(slug);
    }
  }
  return ordered;
}
