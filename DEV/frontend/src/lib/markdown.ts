/** Light markdown for chat replies: **bold**, bullet and numbered lists, line breaks.
    Output is plain text runs, rendered as React text, so model output never becomes HTML. */
export type Run = { text: string; bold: boolean };
export type Block = { type: 'p' | 'ul' | 'ol'; lines: Run[][]; start?: number };

const runs = (s: string): Run[] =>
  s.split(/\*\*(.+?)\*\*/).map((text, i) => ({ text, bold: i % 2 === 1 })).filter((r) => r.text);

export function parseMarkdown(src: string): Block[] {
  const blocks: Block[] = [];
  let cur: Block | undefined;
  for (const raw of src.split(/\r?\n/)) {
    const line = raw.trim();
    if (!line) { cur = undefined; continue; }
    const ul = /^[-*•]\s+(.*)$/.exec(line);
    const ol = /^(\d+)[.)]\s+(.*)$/.exec(line);
    const h = /^#{1,6}\s+(.*)$/.exec(line);
    const type = ul ? 'ul' : ol ? 'ol' : 'p';
    const content = ul ? runs(ul[1] ?? '') : ol ? runs(ol[2] ?? '') : h ? [{ text: h[1] ?? '', bold: true }] : runs(line);
    if (cur?.type !== type) {
      cur = ol ? { type, start: Number(ol[1]), lines: [] } : { type, lines: [] };
      blocks.push(cur);
    }
    cur.lines.push(content);
  }
  return blocks;
}
