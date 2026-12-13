// 0.17.1: Markdown in Copilot answers, parsed to plain data. markdown-view.jsx turns it into React elements, never into
// HTML, so model text can't inject markup. Covers what answers use: paragraphs, headings, lists (nested), tables,
// quotes, code blocks, rules, **bold**, *italic*, `code` and links (http(s) or in-app paths only).
const SAFE_LINK = /^(https?:\/\/|\/(?!\/))/i;
const INLINE = /(`+)([^`]+?)\1|\*\*(?=\S)(.+?)(?<=\S)\*\*|__(?=\S)(.+?)(?<=\S)__|\[([^\]]+)\]\(([^)\s]+)\)|(?<![\w*])\*(?=[^\s*])(.+?)(?<=[^\s*])\*(?![\w*])|(?<![\w_])_(?=[^\s_])(.+?)(?<=[^\s_])_(?![\w_])/g;
const ITEM = /^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$/;
const FENCE = /^\s*(```|~~~)/;

export function inline(text) {
  const out = [];
  let last = 0, m;
  const re = new RegExp(INLINE.source, 'g');
  while ((m = re.exec(text))) {
    if (m.index > last) out.push({t: 'text', v: text.slice(last, m.index)});
    if (m[1]) out.push({t: 'code', v: m[2]});
    else if (m[3] !== undefined || m[4] !== undefined) out.push({t: 'b', c: inline(m[3] ?? m[4])});
    else if (m[5] !== undefined) out.push(SAFE_LINK.test(m[6]) ? {t: 'a', href: m[6], c: inline(m[5])} : {t: 'text', v: m[5]});
    else out.push({t: 'i', c: inline(m[7] ?? m[8])});
    last = re.lastIndex;
  }
  if (last < text.length) out.push({t: 'text', v: text.slice(last)});
  return out;
}

const isRule = l => /^\s*([-*_])(\s*\1){2,}\s*$/.test(l);
const isSep = l => /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(l);
const cells = l => l.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(c => inline(c.trim()));
const startsBlock = (l, next) => /^#{1,6}\s/.test(l) || FENCE.test(l) || ITEM.test(l) || /^\s*>/.test(l) || isRule(l) ||
  (l.includes('|') && next !== undefined && isSep(next));

function list(lines, i, indent) {
  const ordered = /^\d/.test(lines[i].trim());
  const block = {t: ordered ? 'ol' : 'ul', start: ordered ? parseInt(lines[i].trim(), 10) || 1 : 1, items: []};
  while (i < lines.length) {
    const l = lines[i];
    if (!l.trim()) {
      const next = lines[i + 1]?.match(ITEM);
      if (next && next[1].length >= indent) { i++; continue; }
      break;
    }
    const m = l.match(ITEM);
    if (m) {
      const at = m[1].length;
      if (at < indent) break;
      if (at > indent && block.items.length) {
        const sub = list(lines, i, at);
        block.items[block.items.length - 1].sub.push(sub.block);
        i = sub.i;
        continue;
      }
      block.items.push({c: inline(m[3]), sub: []});
      i++;
      continue;
    }
    if (/^\s+\S/.test(l) && block.items.length) {  // a wrapped line of the item above
      block.items[block.items.length - 1].c.push({t: 'text', v: ' '}, ...inline(l.trim()));
      i++;
      continue;
    }
    break;
  }
  return {block, i};
}

export function parseMarkdown(src) {
  const lines = String(src || '').replace(/\r\n?/g, '\n').split('\n');
  const blocks = [];
  let i = 0;
  while (i < lines.length) {
    const l = lines[i];
    let m;
    if (!l.trim()) { i++; continue; }
    if (FENCE.test(l)) {
      const body = [];
      for (i++; i < lines.length && !FENCE.test(lines[i]); i++) body.push(lines[i]);
      i++;
      blocks.push({t: 'pre', v: body.join('\n')});
    } else if ((m = l.match(/^(#{1,6})\s+(.*)$/))) {
      blocks.push({t: 'h', level: Math.min(m[1].length, 3), c: inline(m[2].replace(/\s#+\s*$/, ''))});
      i++;
    } else if (isRule(l)) {
      blocks.push({t: 'hr'});
      i++;
    } else if (l.includes('|') && i + 1 < lines.length && isSep(lines[i + 1])) {
      const head = cells(l), rows = [];
      for (i += 2; i < lines.length && lines[i].trim() && lines[i].includes('|'); i++) rows.push(cells(lines[i]));
      blocks.push({t: 'table', head, rows});
    } else if (/^\s*>/.test(l)) {
      const body = [];
      for (; i < lines.length && /^\s*>/.test(lines[i]); i++) body.push(lines[i].replace(/^\s*>\s?/, ''));
      blocks.push({t: 'quote', c: parseMarkdown(body.join('\n'))});
    } else if ((m = l.match(ITEM))) {
      const r = list(lines, i, m[1].length);
      blocks.push(r.block);
      i = r.i;
    } else {
      const c = [];
      for (; i < lines.length && lines[i].trim() && (!c.length || !startsBlock(lines[i], lines[i + 1])); i++) {
        if (c.length) c.push({t: 'br'});
        c.push(...inline(lines[i].trim()));
      }
      blocks.push({t: 'p', c});
    }
  }
  return blocks;
}
