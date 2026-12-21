import type { Schema } from '../../data/resource';
import { isSpeechMode } from '../../../shared/chatSpeech';
import { createVoiceService } from './service';

let service: ReturnType<typeof createVoiceService> | undefined;

export const handler: Schema['generateChatSpeech']['functionHandler'] = async event => {
  // AppSync enforces user-pool authentication; never accept identity from input.
  if (!event.identity || !('sub' in event.identity) || !event.identity.sub) throw new Error('Sign in to use voice.');
  const { text, mode } = event.arguments;
  if (!isSpeechMode(mode)) throw new Error('Invalid speech mode.');
  service ??= createVoiceService({
    apiKey: process.env.ELEVENLABS_API_KEY ?? '',
    voiceIds: { brain: process.env.ELEVENLABS_VOICE_ID_BRAIN, game_master: process.env.ELEVENLABS_VOICE_ID_GM },
  });
  return service(text, mode);
};
