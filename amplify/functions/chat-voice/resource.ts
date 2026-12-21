import { defineFunction, secret } from '@aws-amplify/backend';

export const chatVoice = defineFunction({
  name: 'chat-voice',
  resourceGroupName: 'data',
  timeoutSeconds: 30,
  environment: {
    ELEVENLABS_API_KEY: secret('ELEVENLABS_API_KEY'),
    ELEVENLABS_VOICE_ID_BRAIN: process.env.ELEVENLABS_VOICE_ID_BRAIN ?? '',
    ELEVENLABS_VOICE_ID_GM: process.env.ELEVENLABS_VOICE_ID_GM ?? '',
  },
});
