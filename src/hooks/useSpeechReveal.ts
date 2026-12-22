import { useEffect, useState } from 'react';
import type { SpeechPlayback } from '../chat/speech';
import { createSpeechRevealTimeline } from '../utils/speechReveal';
import { useMediaQuery } from './useMediaQuery';

/** A monotonic, presentation-only reveal for fresh automatic narration.
 * null means show all text; zero means wait for the first spoken word. */
export function useSpeechReveal(pending: boolean, playback?: SpeechPlayback): number | null {
  const reducedMotion = useMediaQuery('(prefers-reduced-motion: reduce)');
  const [offset, setOffset] = useState<number | null>(0);
  useEffect(() => {
    if (!pending) return;
    if (reducedMotion) { setOffset(null); return; }
    if (!playback) return;
    let lastBoundary = -1;
    const advance = (next: number) => {
      if (next <= lastBoundary) return;
      lastBoundary = next;
      setOffset(previous => previous === null ? null : Math.max(previous, next));
    };
    advance(playback.offset); // Previous chunks have finished.
    if (playback.preparing) return;
    if (!playback.alignment) { setOffset(null); return; }
    const audio = playback.audio;
    const at = createSpeechRevealTimeline(playback.alignment);
    const end = playback.offset + playback.alignment.characters.join('').length;
    let frame = 0;
    let buffering = false;
    const playing = () => !playback.signal?.aborted && !document.hidden && !buffering
      && !audio.paused && !audio.ended && !audio.seeking && audio.readyState >= 3;
    const suspend = () => { cancelAnimationFrame(frame); frame = 0; };
    const update = () => { if (playing()) advance(playback.offset + at(audio.currentTime)); };
    const tick = () => { frame = 0; update(); if (playing()) frame = requestAnimationFrame(tick); };
    const resume = () => { update(); if (!frame && playing()) frame = requestAnimationFrame(tick); };
    const play = () => { buffering = false; resume(); };
    const wait = () => { buffering = true; suspend(); };
    const finish = () => { suspend(); if (!playback.signal?.aborted) advance(end); };
    const release = () => { suspend(); setOffset(null); };
    const visibility = () => { if (document.hidden) suspend(); else resume(); };
    const events: Array<[string, () => void]> = [
      ['playing', play], ['seeked', play], ['timeupdate', resume], ['ratechange', resume],
      ['waiting', wait], ['stalled', wait], ['pause', suspend], ['seeking', suspend],
      ['ended', finish], ['error', release],
    ];
    events.forEach(([name, listener]) => audio.addEventListener(name, listener));
    document.addEventListener('visibilitychange', visibility);
    playback.signal?.addEventListener('abort', release, { once: true });
    if (playback.signal?.aborted) release();
    else resume();
    return () => {
      suspend();
      events.forEach(([name, listener]) => audio.removeEventListener(name, listener));
      document.removeEventListener('visibilitychange', visibility);
      playback.signal?.removeEventListener('abort', release);
    };
  }, [pending, playback, reducedMotion]);
  return pending && !reducedMotion ? offset : null;
}
