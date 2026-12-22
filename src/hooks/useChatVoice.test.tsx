import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { useChatVoice } from './useChatVoice';
import type { Message } from '../components/MessageBubble';
import type { GeneratedSpeech } from '../api/chatVoice';

const generate = vi.hoisted(() => vi.fn());
vi.mock('../api/chatVoice', () => ({ generateChatSpeech: generate }));

class FakeAudio extends EventTarget {
  static instances: FakeAudio[] = [];
  src = '';
  pause = vi.fn();
  load = vi.fn();
  removeAttribute = vi.fn();
  play = vi.fn(async () => {});
  constructor() { super(); FakeAudio.instances.push(this); }
}
const reply = (content: string, overrides: Partial<Message> = {}): Message => ({ role: 'assistant', content, populateOnMount: true, ...overrides });

beforeEach(() => {
  FakeAudio.instances = [];
  generate.mockReset().mockResolvedValue({ blob: new Blob(['audio'], { type: 'audio/mpeg' }), alignment: null });
  vi.stubGlobal('Audio', FakeAudio);
  vi.stubGlobal('URL', Object.assign(class {}, { createObjectURL: vi.fn(() => 'blob:voice'), revokeObjectURL: vi.fn() }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it('starts muted and never generates speech for arrivals while muted', () => {
  const { result, rerender } = renderHook(({ messages }) => useChatVoice('brain', messages, 'brain'), { initialProps: { messages: [] as Message[] } });
  rerender({ messages: [reply('Hello there.')] });
  expect(result.current.enabled).toBe(false);
  expect(generate).not.toHaveBeenCalled();
});

it('unmute reads only the latest completed reply, strips markdown, and mute stops playback', async () => {
  const { result } = renderHook(() => useChatVoice('brain', [reply('Older reply'), reply('Hello **friend**.')], 'brain'));
  act(() => result.current.toggle());
  await waitFor(() => expect(result.current.status).toBe('playing'));
  expect(generate).toHaveBeenCalledExactlyOnceWith('Hello friend.', 'brain', expect.any(AbortSignal));
  act(() => result.current.toggle());
  expect(result.current.enabled).toBe(false);
  expect(result.current.status).toBe('idle');
  expect(FakeAudio.instances[0].pause).toHaveBeenCalled();
  expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:voice');
});

it('speaks completed streamed replies once and does not narrate reasoning or user text', async () => {
  const { result, rerender } = renderHook(({ messages }) => useChatVoice('gm', messages, 'game_master'), { initialProps: { messages: [] as Message[] } });
  act(() => result.current.toggle());
  rerender({ messages: [{ role: 'user', content: 'My action' }, reply('A door', { isTyping: true, reasoning: 'Secret plan' })] });
  expect(generate).not.toHaveBeenCalled();
  rerender({ messages: [{ role: 'user', content: 'My action' }, reply('A door opens.', { messageId: 'r1', reasoning: 'Secret plan' })] });
  await waitFor(() => expect(result.current.status).toBe('playing'));
  rerender({ messages: [{ role: 'user', content: 'My action' }, reply('A door opens.', { messageId: 'r1', sensations: ['hidden'] })] });
  expect(generate).toHaveBeenCalledExactlyOnceWith('A door opens.', 'game_master', expect.any(AbortSignal));
});

it('does not autoplay hydrated history and stops when changing conversations', async () => {
  const { result, rerender } = renderHook(({ id, messages }) => useChatVoice(id, messages, 'brain'), { initialProps: { id: 'brain', messages: [] as Message[] } });
  act(() => result.current.toggle());
  rerender({ id: 'brain', messages: [reply('History', { populateOnMount: false })] });
  expect(generate).not.toHaveBeenCalled();
  act(() => result.current.listen('Read this reply'));
  await waitFor(() => expect(result.current.status).toBe('playing'));
  rerender({ id: 'gm', messages: [reply('Different history', { populateOnMount: false })] });
  expect(result.current.status).toBe('idle');
  expect(generate).toHaveBeenCalledTimes(1);
});

it('ignores a late generation after mute and makes no subsequent chunk requests', async () => {
  let resolve!: (value: GeneratedSpeech) => void;
  generate.mockImplementationOnce(() => new Promise<GeneratedSpeech>(done => { resolve = done; }));
  const { result } = renderHook(() => useChatVoice('brain', [], 'brain'));
  act(() => result.current.toggle());
  act(() => result.current.listen('A'.repeat(1800)));
  await waitFor(() => expect(generate).toHaveBeenCalledTimes(1));
  act(() => result.current.toggle());
  await act(async () => { resolve({ blob: new Blob(['audio']), alignment: null }); });
  expect(URL.createObjectURL).not.toHaveBeenCalled();
  expect(generate).toHaveBeenCalledTimes(1);
});

it('Listen reads every chunk while muted without enabling narration of subsequent replies', async () => {
  const { result, rerender } = renderHook(({ messages }) => useChatVoice('brain', messages, 'brain'), { initialProps: { messages: [] as Message[] } });
  act(() => result.current.listen('A'.repeat(1800)));
  await waitFor(() => expect(result.current.status).toBe('playing'));
  expect(result.current.enabled).toBe(false);
  rerender({ messages: [reply('A new silent reply.', { messageId: 'new' })] });
  expect(generate).toHaveBeenCalledTimes(1);
  act(() => { FakeAudio.instances[0].dispatchEvent(new Event('ended')); });
  await waitFor(() => expect(generate).toHaveBeenCalledTimes(2));
  expect(result.current.enabled).toBe(false);
  await waitFor(() => expect(result.current.status).toBe('playing'));
  act(() => { FakeAudio.instances[0].dispatchEvent(new Event('ended')); });
  await waitFor(() => expect(result.current.status).toBe('idle'));
  expect(result.current.enabled).toBe(false);
  rerender({ messages: [reply('A new silent reply.', { messageId: 'new' }), reply('Another silent reply.', { messageId: 'newer' })] });
  expect(generate).toHaveBeenCalledTimes(2);
});

it('Listen also preserves an explicitly unmuted preference after playback', async () => {
  const { result } = renderHook(() => useChatVoice('brain', [], 'brain'));
  act(() => result.current.toggle());
  act(() => result.current.listen('A chosen reply.'));
  await waitFor(() => expect(result.current.status).toBe('playing'));
  act(() => { FakeAudio.instances[0].dispatchEvent(new Event('ended')); });
  await waitFor(() => expect(result.current.status).toBe('idle'));
  expect(result.current.enabled).toBe(true);
});

it('binds timing to the exact chosen message and clears it when stopped', async () => {
  const selected = reply('Hi', { messageId: 'selected' });
  const alignment = { characters: ['H', 'i'], startTimes: [0, .1], endTimes: [.1, .2] };
  generate.mockResolvedValueOnce({ blob: new Blob(['audio']), alignment });
  const { result } = renderHook(() => useChatVoice('brain', [selected], 'brain'));
  act(() => result.current.listen(selected.content, selected));
  await waitFor(() => expect(result.current.status).toBe('playing'));
  expect(result.current.playback).toMatchObject({ message: selected, text: 'Hi', offset: 0, alignment });
  expect(result.current.enabled).toBe(false);
  act(() => result.current.stop());
  expect(result.current.playback).toBeNull();
});

it('mirrors actual pause and buffering events without changing the automatic mute preference', async () => {
  const { result } = renderHook(() => useChatVoice('brain', [], 'brain'));
  act(() => result.current.listen('A chosen reply.'));
  await waitFor(() => expect(result.current.status).toBe('playing'));
  act(() => { FakeAudio.instances[0].dispatchEvent(new Event('pause')); });
  expect(result.current.status).toBe('paused'); expect(result.current.enabled).toBe(false);
  act(() => { FakeAudio.instances[0].dispatchEvent(new Event('waiting')); });
  expect(result.current.status).toBe('loading');
  act(() => { FakeAudio.instances[0].dispatchEvent(new Event('playing')); });
  expect(result.current.status).toBe('playing'); expect(result.current.enabled).toBe(false);
});

it('surfaces provider failures, returns to muted, and does not interrupt text chat', async () => {
  generate.mockRejectedValueOnce(new Error('Voice unavailable'));
  const { result } = renderHook(() => useChatVoice('brain', [], 'brain'));
  act(() => result.current.listen('Hello'));
  await waitFor(() => expect(result.current.error).toBe('Voice unavailable'));
  expect(result.current.enabled).toBe(false);
  expect(result.current.status).toBe('idle');
});

it('queues replies in order and does not replay duplicate subscription arrivals', async () => {
  const { result, rerender } = renderHook(({ messages }) => useChatVoice('brain', messages, 'brain'), { initialProps: { messages: [] as Message[] } });
  act(() => result.current.toggle());
  rerender({ messages: [reply('First reply', { messageId: 'one' })] });
  await waitFor(() => expect(result.current.status).toBe('playing'));
  rerender({ messages: [reply('First reply', { messageId: 'one' }), reply('Second reply', { messageId: 'two' }), reply('Second reply', { messageId: 'two' })] });
  expect(generate).toHaveBeenCalledTimes(1);
  act(() => { FakeAudio.instances[0].dispatchEvent(new Event('ended')); });
  await waitFor(() => expect(generate).toHaveBeenCalledTimes(2));
  expect(generate.mock.calls.map(call => call[0])).toEqual(['First reply', 'Second reply']);
});

it('clearing playback discards queued replies without replaying them', async () => {
  const { result, rerender } = renderHook(({ messages }) => useChatVoice('brain', messages, 'brain'), { initialProps: { messages: [] as Message[] } });
  act(() => result.current.toggle());
  rerender({ messages: [reply('First reply', { messageId: 'one' }), reply('Queued reply', { messageId: 'two' })] });
  await waitFor(() => expect(result.current.status).toBe('playing'));
  act(() => result.current.stop());
  await act(async () => {});
  expect(result.current.status).toBe('idle');
  expect(generate).toHaveBeenCalledTimes(1);
});

it('replays every chunk with its original audio and timing without another synthesis request', async () => {
  const selected = reply('A'.repeat(900) + 'B', { messageId: 'long' });
  const first = { blob: new Blob(['first']), alignment: null };
  const last = { blob: new Blob(['last']), alignment: { characters: ['B'], startTimes: [0], endTimes: [.2] } };
  generate.mockResolvedValueOnce(first).mockResolvedValueOnce(last);
  const { result } = renderHook(() => useChatVoice('brain', [selected], 'brain', 'account'));
  for (let replay = 0; replay < 2; replay++) {
    act(() => result.current.listen(selected.content, selected));
    await waitFor(() => expect(result.current.playback?.offset).toBe(0));
    await waitFor(() => expect(result.current.status).toBe('playing'));
    act(() => { FakeAudio.instances[0].dispatchEvent(new Event('ended')); });
    await waitFor(() => expect(result.current.playback).toMatchObject({ message: selected, offset: 900, alignment: last.alignment }));
    await waitFor(() => expect(result.current.status).toBe('playing'));
    act(() => { FakeAudio.instances[0].dispatchEvent(new Event('ended')); });
    await waitFor(() => expect(result.current.status).toBe('idle'));
  }
  expect(generate).toHaveBeenCalledTimes(2);
  expect(vi.mocked(URL.createObjectURL).mock.calls).toEqual([[first.blob], [last.blob], [first.blob], [last.blob]]);
  expect(result.current.enabled).toBe(false);
});

it('isolates clips by conversation and account and drops them on chat clear', async () => {
  const selected = reply('Same wording', { messageId: 'same' });
  const { result, rerender } = renderHook(({ id, account }) => useChatVoice(id, [selected], 'brain', account),
    { initialProps: { id: 'brain', account: 'first' } });
  async function listen(expectCalls: number, message = selected) {
    act(() => result.current.listen(message.content, message));
    await waitFor(() => expect(result.current.status).toBe('playing'));
    expect(generate).toHaveBeenCalledTimes(expectCalls);
    act(() => { FakeAudio.instances[0].dispatchEvent(new Event('ended')); });
    await waitFor(() => expect(result.current.status).toBe('idle'));
  }
  await listen(1);
  rerender({ id: 'gm', account: 'first' });
  await listen(2);
  rerender({ id: 'brain', account: 'first' });
  await listen(2);
  await listen(3, { ...selected, content: 'Edited wording' });
  rerender({ id: 'brain', account: 'second' });
  await listen(4);
  act(() => result.current.clear());
  await listen(5);
});

it('does not cache a rejected synthesis or a response that arrives after cancellation', async () => {
  let resolve!: (clip: GeneratedSpeech) => void;
  generate.mockRejectedValueOnce(new Error('Provider unavailable'));
  generate.mockImplementationOnce(() => new Promise<GeneratedSpeech>(done => { resolve = done; }));
  const { result } = renderHook(() => useChatVoice('brain', [], 'brain', 'account'));
  act(() => result.current.listen('Try again'));
  await waitFor(() => expect(result.current.error).toBe('Provider unavailable'));
  act(() => result.current.listen('Try again'));
  await waitFor(() => expect(generate).toHaveBeenCalledTimes(2));
  act(() => result.current.stop());
  await act(async () => { resolve({ blob: new Blob(['late']), alignment: null }); });
  expect(URL.createObjectURL).not.toHaveBeenCalled();
  act(() => result.current.listen('Try again'));
  await waitFor(() => expect(result.current.status).toBe('playing'));
  expect(generate).toHaveBeenCalledTimes(3);
});

it('cancels playback and isolates cached audio when the same conversation changes mode', async () => {
  const selected = reply('Same wording', { messageId: 'same' });
  const brain = { blob: new Blob(['brain']), alignment: null };
  const gm = { blob: new Blob(['gm']), alignment: null };
  generate.mockResolvedValueOnce(brain).mockResolvedValueOnce(gm);
  const { result, rerender } = renderHook(
    ({ mode }: { mode: 'brain' | 'game_master' }) => useChatVoice('same-chat', [selected], mode, 'account'),
    { initialProps: { mode: 'brain' } },
  );
  const listen = () => act(() => result.current.listen(selected.content, selected));
  listen();
  await waitFor(() => expect(result.current.status).toBe('playing'));
  const previousSignal = generate.mock.calls[0][2] as AbortSignal;
  rerender({ mode: 'game_master' });
  expect(previousSignal.aborted).toBe(true);
  expect(result.current.playback).toBeNull();
  listen();
  await waitFor(() => expect(result.current.status).toBe('playing'));
  expect(generate).toHaveBeenNthCalledWith(2, 'Same wording', 'game_master', expect.any(AbortSignal));
  rerender({ mode: 'brain' });
  listen();
  await waitFor(() => expect(result.current.status).toBe('playing'));
  expect(generate).toHaveBeenCalledTimes(2);
  expect(vi.mocked(URL.createObjectURL).mock.calls).toEqual([[brain.blob], [gm.blob], [brain.blob]]);
});


it('holds only new automatically narrated replies from their first streamed token through queued playback', async () => {
  const { result, rerender } = renderHook(({ messages }) => useChatVoice('brain', messages, 'brain'),
    { initialProps: { messages: [] as Message[] } });
  act(() => result.current.toggle());
  const first = reply('Hello there.', { messageId: 'first' });
  rerender({ messages: [{ ...first, content: 'Hello', isTyping: true }] });
  expect(result.current.pendingSpeech.has('first')).toBe(true);
  expect(generate).not.toHaveBeenCalled();
  rerender({ messages: [first] });
  await waitFor(() => expect(result.current.status).toBe('playing'));
  expect(result.current.playback?.messageKey).toBe('first');
  const second = reply('Another thought.', { messageId: 'second' });
  rerender({ messages: [first, second] });
  expect([...result.current.pendingSpeech]).toEqual(['first', 'second']);
  expect(generate).toHaveBeenCalledTimes(1);
  act(() => FakeAudio.instances[0].dispatchEvent(new Event('ended')));
  await waitFor(() => expect(result.current.playback?.messageKey).toBe('second'));
  expect([...result.current.pendingSpeech]).toEqual(['second']);
  act(() => result.current.stop());
  expect(result.current.pendingSpeech.size).toBe(0);
});

it('never hides hydrated or already-arriving muted text when voice is turned on', async () => {
  const history = reply('Existing history.', { messageId: 'history', populateOnMount: false });
  const current = reply('Still arriving.', { messageId: 'current', isTyping: true });
  const { result, rerender } = renderHook(({ messages }) => useChatVoice('brain', messages, 'brain'),
    { initialProps: { messages: [history] as Message[] } });
  rerender({ messages: [history, current] });
  act(() => result.current.toggle());
  await waitFor(() => expect(result.current.status).toBe('playing'));
  rerender({ messages: [history, { ...current, isTyping: false }] });
  expect(result.current.pendingSpeech.size).toBe(0);
  act(() => result.current.stop());
});

it('releases held text when a stream fails or a voice request fails', async () => {
  const { result, rerender } = renderHook(({ messages }) => useChatVoice('brain', messages, 'brain'),
    { initialProps: { messages: [] as Message[] } });
  act(() => result.current.toggle());
  const broken = reply('Partial response', { messageId: 'broken', isTyping: true });
  rerender({ messages: [broken] });
  expect(result.current.pendingSpeech.has('broken')).toBe(true);
  rerender({ messages: [{ ...broken, isTyping: false, streamError: 'Interrupted' }] });
  expect(result.current.pendingSpeech.size).toBe(0);
  generate.mockRejectedValueOnce(new Error('Provider unavailable'));
  rerender({ messages: [{ ...broken, isTyping: false, streamError: 'Interrupted' }, reply('Next', { messageId: 'next' })] });
  await waitFor(() => expect(result.current.error).toBe('Provider unavailable'));
  expect(result.current.pendingSpeech.size).toBe(0);
  expect(result.current.enabled).toBe(false);
});

it('releases streaming and queued text on mute without hiding it again after unmute', () => {
  const { result, rerender } = renderHook(({ messages }) => useChatVoice('brain', messages, 'brain'),
    { initialProps: { messages: [] as Message[] } });
  act(() => result.current.toggle());
  const streaming = reply('Partial', { messageId: 'streaming', isTyping: true });
  rerender({ messages: [streaming] });
  expect(result.current.pendingSpeech.has('streaming')).toBe(true);
  act(() => result.current.toggle());
  expect(result.current.pendingSpeech.size).toBe(0);
  act(() => result.current.toggle());
  rerender({ messages: [{ ...streaming, content: 'Partial additional text' }] });
  expect(result.current.pendingSpeech.size).toBe(0);
});

it('does not hold or synthesize unrevealed dice narration or hidden system messages', async () => {
  const { result, rerender } = renderHook(({ messages }) => useChatVoice('gm', messages, 'game_master'),
    { initialProps: { messages: [] as Message[] } });
  act(() => result.current.toggle());
  const die = reply('', { messageId: 'roll', diceRoll: { requestId: 'roll', statName: 'dexterity', phase: 'rolling' } });
  const narration = reply('You land safely.', { messageId: 'narration' });
  const hidden = reply('[SYSTEM: internal marker]', { messageId: 'internal' });
  rerender({ messages: [hidden, die, narration] });
  expect(result.current.pendingSpeech.size).toBe(0);
  expect(generate).not.toHaveBeenCalled();
  rerender({ messages: [hidden, { ...die, diceRoll: { ...die.diceRoll!, phase: 'submitted' } }, narration] });
  expect(result.current.pendingSpeech.has('narration')).toBe(true);
  await waitFor(() => expect(generate).toHaveBeenCalledExactlyOnceWith('You land safely.', 'game_master', expect.any(AbortSignal)));
});
