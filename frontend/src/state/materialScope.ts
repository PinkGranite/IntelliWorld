export interface MaterialMention {
  start: number;
  end: number;
  query: string;
}

export function activeMaterialMention(
  value: string,
  cursor: number,
): MaterialMention | undefined {
  const prefix = value.slice(0, cursor);
  const start = prefix.lastIndexOf("@");
  if (start < 0 || (start > 0 && !/\s/.test(prefix[start - 1]))) return undefined;
  const query = prefix.slice(start + 1);
  if (query.includes("\n")) return undefined;
  return { start, end: cursor, query };
}

export function removeMaterialMention(
  value: string,
  mention: MaterialMention,
): { value: string; cursor: number } {
  const before = value.slice(0, mention.start).replace(/\s+$/, "");
  const after = value.slice(mention.end).replace(/^\s+/, "");
  const separator = before && after ? " " : "";
  return { value: `${before}${separator}${after}`, cursor: before.length + separator.length };
}
