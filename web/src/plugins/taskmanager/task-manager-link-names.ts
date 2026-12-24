
export interface NamedParts {
  board?: { slug: string; title: string };
  board_round?: { slug: string };
  files?: readonly { id: string; name: string }[];
  artifact?: { id: string; title: string };
}

export interface LinkName {
  match: string;
  name: string;
}

const GENERIC_LABEL = /^(?:link|open(?: link)?|here|this|view|click here|url|board|file|page)$/i;

const LINKS = /\[([^\]\n]*)\]\((https?:\/\/[^)\s]+)\)|(https?:\/\/[^\s)\]]+?)(?=[.,;:!?]*(?:\s|$|\)))/g;

export function linkNamesOf(message: NamedParts): LinkName[] {
  const out: LinkName[] = [];
  if (message.board) out.push({ match: message.board.slug, name: message.board.title || message.board.slug });
  if (message.board_round) out.push({ match: message.board_round.slug, name: message.board_round.slug });
  for (const file of message.files ?? []) out.push({ match: file.id, name: file.name });
  if (message.artifact) out.push({ match: message.artifact.id, name: message.artifact.title });
  return out.filter((entry) => entry.match !== '' && entry.name !== '');
}

function nameFor(href: string, names: readonly LinkName[]): string | null {
  return names.find((entry) => href.includes(entry.match))?.name ?? null;
}

const labelOf = (name: string): string => name.replace(/[[\]]/g, '');

export function nameLinks(text: string, names: readonly LinkName[]): string {
  if (names.length === 0 || !text.includes('http')) return text;
  return text.replace(LINKS, (whole, label: string | undefined, href: string | undefined, bare: string | undefined) => {
    const address = href ?? bare ?? '';
    const name = nameFor(address, names);
    if (!name) return whole;
    if (label !== undefined && !GENERIC_LABEL.test(label.trim()) && label.trim() !== '' && label.trim() !== address) return whole;
    return `[${labelOf(name)}](${address})`;
  });
}

export function linkNamesOfShared(shared: readonly { name: string; shared?: { round?: { slug: string }; file?: { id: string }; artifact?: { id: string } } }[]): LinkName[] {
  return shared.flatMap((entry) => {
    const match = entry.shared?.round?.slug ?? entry.shared?.file?.id ?? entry.shared?.artifact?.id ?? '';
    return match === '' || entry.name === '' ? [] : [{ match, name: entry.name }];
  });
}
