import { act, cleanup, render } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import MessageList from '../components/MessageList';
import type { Message } from '../components/MessageBubble';
import type { SpeechPlayback } from '../chat/speech';

class AudioClock extends EventTarget {
  currentTime = 0; paused = true; ended = false; seeking = false; readyState = 4;
}
const message: Message = { role: 'assistant', messageId: 'reply', content: 'Hello **dear friend**. Next thought.', populateOnMount: true };
const spoken = 'Hello dear friend. Next thought.';
const timing = (value: string) => ({ characters: [...value], startTimes: [...value].map((_, i) => (i + 1) / 10), endTimes: [...value].map((_, i) => (i + 2) / 10) });
const playback = (clock: AudioClock, chunk = spoken, offset = 0): SpeechPlayback => ({
  message, messageKey: 'reply', audio: clock as unknown as HTMLAudioElement, text: spoken, offset, alignment: timing(chunk),
});
const pendingSpeech = new Set(['reply']);
const frames = new Map<number, FrameRequestCallback>();
let id = 0;
const tick = () => act(() => { const callbacks = [...frames.values()]; frames.clear(); callbacks.forEach(callback => callback(999999)); });
const visible = () => document.querySelector('.cosmic-chat-prose')?.textContent;
const event = (clock: AudioClock, name: string) => act(() => clock.dispatchEvent(new Event(name)));
beforeEach(() => {
  frames.clear(); id = 0;
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} }));
  vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => { frames.set(++id, callback); return id; });
  vi.stubGlobal('cancelAnimationFrame', (frame: number) => frames.delete(frame));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it('holds new narration through preparation and reveals intact Markdown at spoken word starts', () => {
  const clock = new AudioClock();
  const { rerender } = render(<MessageList messages={[{ ...message, isTyping: true }]} pendingSpeech={pendingSpeech} />);
  expect(visible()).toBe('Brain is thinking…');
  rerender(<MessageList messages={[message]} pendingSpeech={pendingSpeech} playback={{ ...playback(clock), alignment: null, preparing: true }} />);
  expect(visible()).toBe('Preparing voice…');
  rerender(<MessageList messages={[message]} pendingSpeech={pendingSpeech} playback={playback(clock)} />);
  expect(visible()).toBe('Preparing voice…');
  clock.paused = false; clock.currentTime = .1; event(clock, 'playing');
  expect(visible()).toBe('Hello');
  tick(); tick();
  expect(visible()).toBe('Hello');
  clock.currentTime = .7; tick();
  expect(visible()).toBe('Hello dear');
  expect(document.querySelector('.cosmic-chat-prose strong')).toHaveTextContent('dear');
  clock.currentTime = 1.2; tick();
  expect(visible()).toBe('Hello dear friend.');
  clock.ended = true; event(clock, 'ended');
  expect(visible()).toBe(spoken);
  rerender(<MessageList messages={[message]} />);
  expect(visible()).toBe(spoken);
});

it('keeps spoken text during pauses and inter-chunk loading, then resumes on the next clip clock', () => {
  const clock = new AudioClock();
  clock.paused = false; clock.currentTime = .7;
  const first = 'Hello dear friend.';
  const { rerender } = render(<MessageList messages={[message]} pendingSpeech={pendingSpeech} playback={playback(clock, first)} />);
  expect(visible()).toBe('Hello dear');
  event(clock, 'waiting');
  clock.currentTime = 1.5; tick();
  expect(visible()).toBe('Hello dear');
  event(clock, 'playing');
  expect(visible()).toBe(first);
  clock.paused = true; event(clock, 'pause');
  clock.currentTime = 0;
  rerender(<MessageList messages={[message]} pendingSpeech={pendingSpeech} playback={{ ...playback(clock, 'Next thought.', first.length + 1), alignment: null, preparing: true }} />);
  expect(visible()).toBe(first);
  rerender(<MessageList messages={[message]} pendingSpeech={pendingSpeech} playback={playback(clock, 'Next thought.', first.length + 1)} />);
  clock.paused = false; clock.currentTime = .1; event(clock, 'playing');
  expect(visible()).toBe(first + ' Next');
  rerender(<MessageList messages={[message]} />);
  expect(visible()).toBe(spoken);
});

it('releases full text on missing timing, cancellation, and reduced motion', () => {
  const clock = new AudioClock();
  const controller = new AbortController();
  const { rerender } = render(<MessageList messages={[message]} pendingSpeech={pendingSpeech} playback={{ ...playback(clock), signal: controller.signal }} />);
  expect(visible()).toBe('Preparing voice…');
  act(() => controller.abort());
  expect(visible()).toBe(spoken);
  rerender(<MessageList key="missing" messages={[message]} pendingSpeech={pendingSpeech} playback={{ ...playback(clock), alignment: null }} />);
  expect(visible()).toBe(spoken);
  vi.stubGlobal('matchMedia', () => ({ matches: true, addEventListener() {}, removeEventListener() {} }));
  rerender(<MessageList key="reduced" messages={[message]} pendingSpeech={pendingSpeech} playback={playback(clock)} />);
  expect(visible()).toBe(spoken);
});

it('catches up when visible again without hiding words on a backward seek', () => {
  const clock = new AudioClock();
  clock.paused = false; clock.currentTime = .7;
  render(<MessageList messages={[message]} pendingSpeech={pendingSpeech} playback={playback(clock)} />);
  expect(visible()).toBe('Hello dear');
  const hidden = vi.spyOn(document, 'hidden', 'get');
  hidden.mockReturnValue(true); act(() => document.dispatchEvent(new Event('visibilitychange')));
  clock.currentTime = 2.5; tick();
  expect(visible()).toBe('Hello dear');
  hidden.mockReturnValue(false); act(() => document.dispatchEvent(new Event('visibilitychange')));
  expect(visible()).toBe('Hello dear friend. Next thought.');
  clock.currentTime = .1; event(clock, 'seeked');
  expect(visible()).toBe(spoken);
  hidden.mockRestore();
});
