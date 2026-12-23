# ElevenLabs chat voice

Brain and Game Master use separate configured voices while sharing the same chat controls. Each new page
starts muted. On desktop, a waveform control in the left command rail toggles
voice across both modes, with a speaking waveform, state light, and Brain voice flyout.
Brain himself gives a playful cursor-local squish and springy rebound when poked;
that gesture does not change audio. Reduced-motion users get static feedback.
On mobile the voice control sits above the composer. Its hover/focus tooltip
suggests hearing Brain. Unmute reads the latest completed
reply and enables narration of new replies. Each assistant reply also has a
Listen button, which reads only that reply without changing automatic voice's
mute preference. While listening once, the global voice control stops playback;
after completion it returns to its existing muted/unmuted state. User messages, internal
thoughts, tool output, and unrevealed dice narration are not spoken.

Muted mode makes no automatic synthesis requests; explicit Listen reads only the
chosen reply. Muting, clearing chat, changing
conversations, or leaving the workspace stops playback and discards queued audio.
Already submitted provider requests may still consume credits; muting prevents
their late audio from playing and stops subsequent chunks. Failures mute voice
with a visible error without interfering with text chat. No browser speech-synthesis
fallback substitutes a different voice. Long replies are narrated in sequential
chunks, with markdown removed. Completed audio chunks and their timing are reused on replay within the signed-in
workspace, keyed by mode as well as conversation and message. The bounded in-memory cache keeps up to 48 chunks or 8 MiB of audio,
whichever limit is reached first, and evicts least-recently-used chunks. Clearing
chat, signing out, changing accounts, or leaving the workspace clears the cache.
Audio is never saved to browser storage, the service-worker cache, or conversation
records.

## Text/audio synchronization

The server uses ElevenLabs' `/with-timestamps` endpoint, returning the audio and
validated original-text character alignment. `shared/chatSpeech.ts` defines the
same contract for the authenticated mutation, local proxy, and browser. Alignment
must match the exact synthesized chunk with finite, ordered timestamps; missing
or mismatched/normalized-only timing falls back to audio-only playback, never
estimated typewriter synchronization.

Fresh replies arriving while automatically unmuted wait for synchronized speech.
Once a completed reply is synthesized, the shared renderer reveals whole words
at their original provider timestamps using `HTMLAudioElement.currentTime`.
Punctuation stays with the word and formatted Markdown is rendered as Markdown,
not cut through syntax. The reveal freezes during a pause or buffer stall, keeps
already-spoken words during chunk preparation, and catches up to the audio clock
after a hidden tab or seek. It never rewinds already-visible text.

The complete authoritative reply remains available for copy and persistence.
Muting, stopping, playback/provider failures, missing timing, and reduced motion
release the full text; Markdown that cannot be mapped exactly to spoken prose
(such as omitted code blocks) also stays readable. No guessed timing is used.
Muted replies keep the normal typewriter reveal. Unmute or Listen on a reply
already on screen retains the full text and existing sentence highlighting.
Queued automatic narration never reveals a later reply ahead of its own speech.
This changes the presentation only: synthesis still starts after the text stream
completes, and no extra provider requests or backend changes are required.

Native CSS Highlights paint a DOM Range across Markdown nodes without rewriting
text, changing the user's Selection, moving focus, or forcing scrolling. Older
browsers use a coarser paragraph cue. Content without an exact prose match (for
example an omitted code block or image description) is not falsely highlighted.
Annotations, tool metadata, buttons, and private narrator trailers are excluded.
All timing state is ephemeral and is cleared on stop/navigation/chat clear.

Release the added optional `ChatSpeech.alignment` schema, function, regenerated
outputs, and frontend together. Existing audio-only responses can still play,
but cannot provide accurate synchronization. No new key permissions or model
inference calls are required. Timing is included in the existing TTS request.

## Server configuration (not applied by this branch)

### Local testing without AWS

Add `ELEVENLABS_API_KEY`, `ELEVENLABS_VOICE_ID_BRAIN`, and `ELEVENLABS_VOICE_ID_GM`
to the project's Git-ignored `.env` file. Use a different provider voice ID for each mode. Restart `npm run demo`,
then visit `http://localhost:5173/?testmode=true` and click **Unmute** or **Listen**.
This generates real speech and consumes ElevenLabs credits, but does not deploy
or invoke AWS. Keep the key unprefixed: **never** use `VITE_ELEVENLABS_API_KEY`.

Vite's server-only middleware reads the key; it is never sent to the browser.
The local paid route accepts only loopback connections, local Host headers,
same-origin requests, JSON POSTs, and the custom request marker. It rejects LAN,
tunnel, foreign-origin, and preflight requests. It allows one generation at a
time, up to 30 requests per minute, bounds input, cancels disconnected requests,
and disables audio caching. It does not exist in production builds or previews.
Synthesis shares the same transport as the deployed handler.

### Deployed backend

- Set the Amplify backend secret **`ELEVENLABS_API_KEY`** through your approved
  deployment workflow. Never put it in a `VITE_*` variable, Amplify outputs,
  client code, Git, or a chat message. The key needs text-to-speech access;
  voice-list access is not required. Set a provider-side credit limit.
- Set **`ELEVENLABS_VOICE_ID_BRAIN`** for Brain and **`ELEVENLABS_VOICE_ID_GM`**
  for Game Master in the Amplify backend build environment. The old unsuffixed
  variable is not used. A missing ID disables speech only for that mode; the
  server never falls back to the other role's voice. IDs stay server-configured.
- The mutation requires the active mode (`brain` or `game_master`), not a voice ID.
  Refresh tabs opened before deployment to pick up the new client contract.
- Deploy the new `chatVoice` function and `generateChatSpeech` AppSync mutation,
  regenerate Amplify outputs, and release the frontend together in **us-east-1**.
  No ElevenLabs account changes, synthesis, or AWS deployment are performed by
  implementing or running the mocked tests.

The authenticated AppSync mutation uses the caller's verified Cognito identity.
It does not reuse the public chat Function URL or accept a supplied owner. Only
signed-in users can invoke it. Text is capped at 1,000 characters per call; the
client uses 900-character chunks. It uses `eleven_flash_v2_5` and low-bandwidth MP3
to keep response size below the AppSync delivery limit. Provider requests time
out after 25 seconds and errors never include provider bodies or credentials.

This is an authenticated synthesis service, not a per-user billing/quota system.
Signed-in users can make repeated requests. Before a broad/public rollout, set
provider credit limits and assess application-level per-user rate limits based
on your account budget. Enabling voice sends the public assistant reply text to
ElevenLabs; their data-processing/retention terms apply. Browser autoplay policies
can require tapping Listen again; blocked playback surfaces an actionable error.

## Validation

`npm test`, `npm run build`, and `npx tsc --noEmit -p amplify/tsconfig.json`
exercise mocked synthesis and type-check the integration without paid API calls.
The build checks the application and Vite/server tooling independently, with
both consuming the shared speech contract directly from source.
With configured credentials in an authorized deployed environment, verify:

1. Fresh Brain and GM sessions remain silent, including on mobile.
2. Unmute reads the latest reply in Brain’s configured voice; new replies play once.
3. Listen reads older replies, without replaying the rest of history.
4. Mute during preparation/playback, switch chats, and clear chat: no late playback.
5. Check mobile Safari/Chromium autoplay behavior and keyboard tooltip/focus access.
6. With voice enabled before sending, verify fresh prose appears at spoken word boundaries, pauses with audio, and is immediately readable after mute. Check formatted prose and a long, multi-chunk reply.
