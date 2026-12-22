import { describe, expect, it } from 'vitest';
import { createSpeechRevealTimeline, revealSpokenMarkdown } from './speechReveal';

const timing = (text: string) => ({
  characters: [...text],
  startTimes: [...text].map((_, i) => (i + 1) / 10),
  endTimes: [...text].map((_, i) => (i + 2) / 10),
});
const textNode = (value: string) => ({ type: 'text', value });
const element = (tagName: string, children = [] as Array<ReturnType<typeof textNode> | ReturnType<typeof nested>>) => ({ type: 'element', tagName, children });
function nested(tagName: string, value: string) { return { type: 'element', tagName, children: [textNode(value)] }; }

describe('speech-driven word reveal', () => {
  it('uses actual starts and punctuation, not elapsed wall time or character count', () => {
    const at = createSpeechRevealTimeline(timing('Hello, world!'));
    expect(at(0)).toBe(0);
    expect(at(.1)).toBe(7);
    expect(at(.79)).toBe(7);
    expect(at(.8)).toBe(13);
    expect(at(100)).toBe(13);
  });

  it('uses UTF-16 offsets for aligned multi-code-unit characters', () => {
    const text = 'Hi 👩‍🚀 there.';
    const at = createSpeechRevealTimeline(timing(text));
    expect(text.slice(0, at(.1))).toBe('Hi 👩‍🚀 ');
    expect(at(100)).toBe(text.length);
  });
});

describe('exact Markdown projection', () => {
  it('preserves inline formatting and whitespace and does not expose the next paragraph', () => {
    const tree = { type: 'root', children: [
      element('p', [textNode('Hello '), nested('strong', 'dear friend'), textNode('.')]),
      textNode('\n'), nested('p', 'Next sentence.'),
    ] };
    revealSpokenMarkdown({ text: 'Hello dear friend. Next sentence.', offset: 11 })(tree);
    expect(tree.children).toEqual([element('p', [textNode('Hello '), nested('strong', 'dear')])]);
  });
  it('leaves a complex or mismatched document fully readable', () => {
    const tree = { type: 'root', children: [nested('p', 'Read this.'), nested('pre', 'code')] };
    const original = structuredClone(tree);
    revealSpokenMarkdown({ text: 'Read this. Code block omitted.', offset: 4 })(tree);
    expect(tree).toEqual(original);
    revealSpokenMarkdown({ text: 'Different text.', offset: 4 })(tree);
    expect(tree).toEqual(original);
  });
});
