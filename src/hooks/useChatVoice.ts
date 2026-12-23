import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { Message } from '../components/MessageBubble';
import { generateChatSpeech } from '../api/chatVoice';
import { speechChunks, spokenText } from '../utils/chatSpeech';
import type { SpeechPlayback } from '../chat/speech';
import type { SpeechMode } from '../../shared/chatSpeech';
import { createVoiceReplayCache } from '../utils/voiceReplayCache';

type VoiceStatus = 'idle' | 'loading' | 'playing' | 'paused';
const arrivalKey = (message: Message, index: number) => message.messageId ?? index;
const messageKey = (message: Message, index: number) => message.messageId ?? `${index}:${message.content}`;
const readable = (message: Message) => message.role === 'assistant' && !message.content.startsWith('[SYSTEM:') && !message.isTyping && !message.streamError && !message.diceRoll && Boolean(message.content.trim());
const visibleMessages = (messages: Message[]) => {
  const rollingIndex = messages.findIndex(message => message.diceRoll?.phase === 'rolling');
  return rollingIndex < 0 ? messages : messages.slice(0, rollingIndex + 1);
};

// Unlock the same media element in the unmute/listen click, including on iOS.
// This is a silent one-sample WAV; no provider call is made to unlock playback.
const SILENCE = 'data:audio/wav;base64,UklGRiUAAABXQVZFZm10IBAAAAABAAEARKwAAESsAAABAAgAZGF0YQEAAACA';

export function useChatVoice(conversationId: string | null | undefined, messages: Message[], mode: SpeechMode, accountId?: string) {
  const cache = useMemo(() => accountId ? createVoiceReplayCache() : null, [accountId]);
  useEffect(() => () => cache?.clear(), [cache]);
  // Deliberately session-only: every fresh page starts silent.
  const [enabled, setEnabled] = useState(false);
  const [status, setStatus] = useState<VoiceStatus>('idle');
  const [error, setError] = useState<string | null>(null);
  const [pendingSpeech, setPendingSpeech] = useState<ReadonlySet<string | number>>(() => new Set());
  const arrivals = useRef(new Set<string | number>());
  const [playback, setPlayback] = useState<SpeechPlayback | null>(null);
  const enabledRef = useRef(false);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const controller = useRef(new AbortController());
  const queue = useRef<Promise<void>>(Promise.resolve());
  const seen = useRef(new Set<string>());
  const currentUrl = useRef<string>();
  const messagesRef = useRef(messages);
  messagesRef.current = messages;

  const stop = useCallback(() => {
    controller.current.abort();
    controller.current = new AbortController();
    queue.current = Promise.resolve();
    const audio = audioRef.current;
    if (audio) { audio.pause(); audio.removeAttribute('src'); audio.load(); }
    if (currentUrl.current) URL.revokeObjectURL(currentUrl.current);
    currentUrl.current = undefined;
    setStatus('idle');
    setPlayback(null);
    setPendingSpeech(previous => previous.size ? new Set() : previous);
  }, []);

  const clear = useCallback(() => {
    stop();
    cache?.clear();
  }, [cache, stop]);

  const enqueue = useCallback((content: string, explicitListen = false, message?: Message, pendingKey?: string | number) => {
    if (!enabledRef.current && !explicitListen) return;
    const text = spokenText(content);
    if (!text) return;
    const signal = controller.current.signal;
    queue.current = queue.current.then(async () => {
      if (signal.aborted) return;
      setError(null);
      try {
        const audio = audioRef.current ?? (audioRef.current = new Audio());
        let offset = 0;
        for (const chunk of speechChunks(text)) {
          signal.throwIfAborted();
          const start = text.indexOf(chunk, offset);
          const key = cache && conversationId
            ? JSON.stringify([mode, conversationId, message?.messageId ?? null, start, chunk])
            : null;
          let clip = key ? cache?.get(key) : undefined;
          if (!clip) {
            setStatus('loading');
            setPlayback({ message, audio, text, offset: start, alignment: null, messageKey: pendingKey, preparing: true, signal });
            clip = await generateChatSpeech(chunk, mode, signal);
            signal.throwIfAborted();
            if (key) cache?.set(key, clip);
          }
          setPlayback({ message, audio, text, offset: start, alignment: clip.alignment, messageKey: pendingKey, signal });
          const url = URL.createObjectURL(clip.blob);
          currentUrl.current = url;
          try {
            await new Promise<void>((resolve, reject) => {
              const cleanup = () => {
                audio.removeEventListener('ended', ended);
                audio.removeEventListener('error', failed);
                audio.removeEventListener('playing', playing);
                audio.removeEventListener('pause', paused);
                audio.removeEventListener('waiting', waiting);
                audio.removeEventListener('stalled', waiting);
                signal.removeEventListener('abort', aborted);
              };
              const ended = () => { cleanup(); resolve(); };
              const failed = () => {
                if (key) cache?.remove(key);
                cleanup();
                reject(new Error('Audio playback failed.'));
              };
              const aborted = () => { cleanup(); reject(new DOMException('Stopped', 'AbortError')); };
              const playing = () => { if (!signal.aborted) setStatus('playing'); };
              const paused = () => { if (!signal.aborted) setStatus('paused'); };
              const waiting = () => { if (!signal.aborted) setStatus('loading'); };
              audio.addEventListener('ended', ended);
              audio.addEventListener('error', failed);
              audio.addEventListener('playing', playing);
              audio.addEventListener('pause', paused);
              audio.addEventListener('waiting', waiting);
              audio.addEventListener('stalled', waiting);
              signal.addEventListener('abort', aborted, { once: true });
              audio.src = url;
              audio.play().then(playing).catch(() => {
                cleanup(); reject(new Error('Tap a reply’s Listen button to allow audio playback.'));
              });
            });
          } finally {
            URL.revokeObjectURL(url);
            if (currentUrl.current === url) currentUrl.current = undefined;
          }
          offset = start + chunk.length;
        }
      } catch (cause) {
        if (!signal.aborted) {
          setError(cause instanceof Error ? cause.message : 'Voice is unavailable.');
          // Do not keep making paid requests when playback or the provider fails.
          enabledRef.current = false;
          setEnabled(false);
          stop();
        }
      } finally {
        if (!signal.aborted) {
          setStatus('idle'); setPlayback(null);
          if (pendingKey !== undefined) setPendingSpeech(previous => {
            const next = new Set(previous); next.delete(pendingKey); return next;
          });
        }
      }
    });
  }, [cache, conversationId, mode, stop]);

  const listen = useCallback((content: string, message?: Message) => {
    stop();
    const audio = audioRef.current ?? (audioRef.current = new Audio());
    audio.src = SILENCE;
    void audio.play().catch(() => { /* A real play rejection is surfaced below. */ });
    setError(null);
    // Mark the current page handled: explicit playback never replays a backlog.
    visibleMessages(messagesRef.current).forEach((message, index) => { if (readable(message)) seen.current.add(messageKey(message, index)); });
    // Listen is a one-reply override, not a change to automatic narration.
    const target = message ?? [...messagesRef.current].reverse().find(item => item.role === 'assistant' && item.content === content);
    enqueue(content, true, target);
  }, [enqueue, stop]);

  const toggle = useCallback(() => {
    if (enabledRef.current) {
      enabledRef.current = false;
      setEnabled(false);
      setError(null);
      stop();
      return;
    }
    // Unmute is an explicit request to hear the latest completed reply.
    enabledRef.current = true;
    setEnabled(true);
    const latest = [...visibleMessages(messagesRef.current)].reverse().find(readable);
    listen(latest?.content ?? '', latest);
  }, [listen, stop]);

  useEffect(() => {
    setError(null);
    seen.current.clear();
    arrivals.current.clear();
    messagesRef.current.forEach((message, index) => {
      if (readable(message)) seen.current.add(messageKey(message, index));
      arrivals.current.add(arrivalKey(message, index));
    });
    stop();
    return stop;
  }, [accountId, conversationId, mode, stop]);

  useEffect(() => {
    // Match MessageList: narration behind a rolling die is not revealed yet.
    const visible = visibleMessages(messages);
    const fresh: Array<string | number> = [];
    const release: Array<string | number> = [];
    const visibleKeys = new Set(visible.map(arrivalKey));
    for (const key of arrivals.current) if (!visibleKeys.has(key)) arrivals.current.delete(key);
    visible.forEach((message, index) => {
      const arrival = arrivalKey(message, index);
      if (!arrivals.current.has(arrival)) {
        arrivals.current.add(arrival);
        // Only hold new replies that arrived with automatic voice on. A
        // later unmute/Listen must never hide text already on screen.
        if (enabledRef.current && message.role === 'assistant'
          && message.populateOnMount && !message.diceRoll && !message.streamError
          && !message.content.startsWith('[SYSTEM:') && !seen.current.has(messageKey(message, index))
          && (message.isTyping || spokenText(message.content))) fresh.push(arrival);
      }
      if (!readable(message)) {
        if (!message.isTyping || message.streamError) release.push(arrival);
        return;
      }
      const key = messageKey(message, index);
      if (seen.current.has(key)) return;
      seen.current.add(key);
      if (!spokenText(message.content)) { release.push(arrival); return; }
      // Hydrated history is never automatically narrated.
      if (message.populateOnMount && enabledRef.current) enqueue(message.content, false, message, arrival);
    });
    setPendingSpeech(previous => {
      const next = new Set(previous);
      fresh.forEach(key => next.add(key));
      release.forEach(key => next.delete(key));
      for (const key of next) if (!visibleKeys.has(key)) next.delete(key);
      return next.size === previous.size && [...next].every(key => previous.has(key)) ? previous : next;
    });
  }, [messages, enqueue]);

  return { enabled, status, error, playback, pendingSpeech, toggle, listen, stop, clear };
}
