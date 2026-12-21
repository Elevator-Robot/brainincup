import { expect, it } from 'vitest';
import { createVoiceReplayCache } from './voiceReplayCache';

const clip = (size: number) => ({ blob: new Blob(['a'.repeat(size)]), alignment: null });

it('evicts the least recently used clip when the entry limit is reached', () => {
  const cache = createVoiceReplayCache(2, 100);
  const first = clip(1);
  cache.set('one', first);
  cache.set('two', clip(1));
  expect(cache.get('one')).toBe(first);
  cache.set('three', clip(1));
  expect(cache.get('two')).toBeUndefined();
  expect(cache.get('one')).toBe(first);
  expect(cache.get('three')).toBeDefined();
});

it('bounds audio bytes, skips oversized clips and releases entries on clear', () => {
  const cache = createVoiceReplayCache(5, 5);
  cache.set('oversized', clip(6));
  expect(cache.get('oversized')).toBeUndefined();
  cache.set('one', clip(2));
  cache.set('two', clip(4));
  expect(cache.get('one')).toBeUndefined();
  expect(cache.get('two')).toBeDefined();
  cache.clear();
  cache.set('three', clip(5));
  expect(cache.get('two')).toBeUndefined();
  expect(cache.get('three')).toBeDefined();
});
