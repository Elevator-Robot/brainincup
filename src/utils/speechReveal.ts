import type { SpeechAlignment } from '../../shared/chatSpeech';

/** Word groups start at the provider's actual character timestamps. Keep
 * punctuation attached to the preceding word and never reveal half a word. */
export function createSpeechRevealTimeline(alignment: SpeechAlignment) {
  const text = alignment.characters.join('');
  const Segmenter = (Intl as typeof Intl & {
    Segmenter?: new (locale: undefined, options: { granularity: 'word' }) => {
      segment(value: string): Iterable<{ index: number; isWordLike?: boolean; segment: string }>;
    };
  }).Segmenter;
  const starts = Segmenter
    ? [...new Segmenter(undefined, { granularity: 'word' }).segment(text)]
      .filter(part => part.isWordLike).map(part => part.index)
    : [...text.matchAll(/\S+/g)].map(part => part.index!);
  // Punctuation or emoji without a word must still be revealed.
  if (!starts.length && text.length) starts.push(0);
  let index = 0, position = 0;
  const words = starts.map((start, word) => {
    while (index < alignment.characters.length - 1 && position + alignment.characters[index].length <= start) {
      position += alignment.characters[index++].length;
    }
    return { time: alignment.startTimes[index], end: starts[word + 1] ?? text.length };
  });
  return (time: number) => {
    if (!Number.isFinite(time) || time < 0) return 0;
    let low = 0, high = words.length;
    while (low < high) {
      const middle = Math.floor((low + high) / 2);
      if (words[middle].time <= time) low = middle + 1;
      else high = middle;
    }
    return low ? words[low - 1].end : 0;
  };
}

interface ProseNode {
  type: string;
  value?: string;
  tagName?: string;
  children?: ProseNode[];
}
const boundaries = new Set(['p', 'li', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'blockquote', 'br', 'ul', 'ol', 'div']);
const unsupported = new Set(['pre', 'img', 'hr', 'input', 'table']);

/** Rehype plugin: reveal rendered Markdown in place, not truncated Markdown
 * syntax. Only pace when the entire rendered prose maps exactly to speech.
 * If it doesn't (e.g. a code block is described rather than spoken), leave
 * the complete Markdown available instead of guessing source offsets. */
export function revealSpokenMarkdown(options: { text: string; offset: number }) {
  return (root: ProseNode) => {
    const { text, offset } = options;
    if (offset >= text.length) return;
    const characters: string[] = [];
    const positions: Array<{ node: ProseNode; end: number } | null> = [];
    let safe = true;
    const space = () => {
      if (characters.length && characters.at(-1) !== ' ') {
        characters.push(' '); positions.push(null);
      }
    };
    const visit = (node: ProseNode) => {
      const tag = node.tagName ?? '';
      if (unsupported.has(tag)) { safe = false; return; }
      if (boundaries.has(tag)) space();
      if (node.type === 'text') {
        const value = node.value ?? '';
        for (let i = 0; i < value.length; i++) {
          if (/\s/.test(value[i])) { space(); continue; }
          characters.push(value[i]); positions.push({ node, end: i + 1 });
        }
      }
      node.children?.forEach(visit);
      if (boundaries.has(tag)) space();
    };
    visit(root);
    if (!safe || characters.join('').trimEnd() !== text) return;
    const last = positions.slice(0, Math.max(0, offset)).reverse().find(position => position !== null);
    if (!last) { root.children = []; return; }
    // Keep every Markdown node before the exact boundary (including whitespace,
    // line breaks and formatting). Trim only the frontier text node.
    let done = false;
    const trim = (node: ProseNode): boolean => {
      if (done) return false;
      if (node === last.node) {
        node.value = (node.value ?? '').slice(0, last.end);
        done = true;
      } else if (node.children) {
        node.children = node.children.filter(trim);
      }
      return true;
    };
    trim(root);
  };
}
