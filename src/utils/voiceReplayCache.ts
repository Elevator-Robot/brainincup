import type { GeneratedSpeech } from '../api/chatVoice';

// Limit both audio bytes and entry count (including the associated timing data).
export function createVoiceReplayCache(maxEntries = 48, maxBytes = 8 * 1024 * 1024) {
  const clips = new Map<string, GeneratedSpeech>();
  let bytes = 0;

  const remove = (key: string) => {
    const clip = clips.get(key);
    if (!clip) return;
    clips.delete(key);
    bytes -= clip.blob.size;
  };

  return {
    get(key: string) {
      const clip = clips.get(key);
      if (clip) {
        clips.delete(key);
        clips.set(key, clip);
      }
      return clip;
    },
    set(key: string, clip: GeneratedSpeech) {
      const size = clip.blob.size;
      if (!size || size > maxBytes || maxEntries < 1) return;
      remove(key);
      clips.set(key, clip);
      bytes += size;
      while (clips.size > maxEntries || bytes > maxBytes) {
        const oldest = clips.keys().next();
        if (oldest.done) break;
        remove(oldest.value);
      }
    },
    remove,
    clear() {
      clips.clear();
      bytes = 0;
    },
  };
}
