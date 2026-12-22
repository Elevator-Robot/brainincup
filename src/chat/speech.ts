import type { SpeechAlignment } from '../../shared/chatSpeech';
import type { Message } from '../components/MessageBubble';

/** Ephemeral playback state, never persisted with conversations. */
export interface SpeechPlayback {
  message?: Message;
  /** Automatic narration uses the same stable key as the transcript. */
  messageKey?: string | number;
  audio: HTMLAudioElement;
  text: string;
  offset: number;
  alignment: SpeechAlignment | null;
  /** True while the next clip is being synthesized, not missing timing. */
  preparing?: boolean;
  signal?: AbortSignal;
}
