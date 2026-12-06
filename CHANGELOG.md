# Changelog

## 0.4.0 (unreleased)

Requires `pipecat-ai>=1.17.0`. Tested with Pipecat 1.17.0 and 1.18.0.

### TTS

- Fixed: after an interruption, the next reply played the rest of the
  interrupted one, and every later reply was shifted by one request. The
  service now replaces the socket on an interruption
  (`InterruptibleTTSService`), which also stops the interrupted synthesis.
- Fixed: a synthesis failure is followed by `EOS` from the server; that `EOS`
  ended the next request early. Error frames are now read in the server's
  current shape (`data.code`, `data.message`).
- Fixed: each sentence pushed its own `TTSStartedFrame`/`TTSStoppedFrame` on
  top of the ones Pipecat pushes; a turn now has one of each.
- Requests are sent as the text arrives and their audio is matched to its
  context in order, so a turn's context closes when its last request ends
  instead of after an idle timeout.
- Every request carries `voice` and `language` (default `F1` and English).
- New `Settings`: `voice`, `language`, `temperature`, changeable during a call
  with `TTSUpdateSettingsFrame`. `voice_id=` and `params=` are deprecated;
  `speed`, `steps` and `visemes` are ignored (they have no effect on Lokutor's
  current model).
- Languages updated to the 13 Lokutor speaks, plus the Spanish regions with
  their own speakers (`es-MX`, `es-AR`, ...).
- Audio is tagged 44.1 kHz and resampled to the pipeline's output rate;
  `sample_rate` now defaults to the pipeline's.
- Connects to `wss://api.lokutor.com/ws/tts` with the key in the `X-API-Key`
  header (it was in the URL).

### STT

- Any input sample rate: audio is resampled to 16 kHz (`send_sample_rate`)
  instead of refusing pipelines that are not at 16 kHz.
- Transcripts are reported finalized when the server confirms the end of the
  session (`done`), with Pipecat's `request_finalize`/`confirm_finalize`,
  instead of marking every final transcript finalized.
- `TranscriptionFrame.language` is a Pipecat `Language`.

### Other

- New example `examples/lokutor-voice-agent.py` (Lokutor STT, OpenAI LLM,
  Lokutor TTS); it replaces the Groq example.
- TTS tests against a local fake of `/ws/tts`.

## 0.3.0 (2026-11-03)

- Added `LokutorSTTService`: streaming speech-to-text over Lokutor's `/ws/stt`
  WebSocket (nine languages, interim and final transcripts, custom vocabulary
  via `keyterms`). Sends `end` when Pipecat's VAD reports the end of the
  user's speech so the final transcript arrives promptly, then reopens the
  session for the next utterance. Tested with Pipecat 1.12.
- Added `pytest` configuration (`pythonpath = ["src"]`) and STT tests.
- README: speech-to-text section and a note on the TTS expression tags
  (`[laugh]`, `[sigh]`, `[breath]` and eight emotion tags).

## 0.2.0 (2026-09-13)

- Fixed end-of-stream detection: the server signals the end of a synthesis
  with the literal text `EOS`, which the old JSON-only check never matched —
  so every utterance hung until the 10s receive timeout and emitted a
  spurious error frame. `run_tts` now finishes promptly on `EOS`.
- Expanded language support from 5 to all 32 Lokutor languages. Any Pipecat
  `Language` (including regional variants such as `Language.EN_US`) is
  normalized to the matching Lokutor base code.
- Send the canonical `language` field on the wire (matches Lokutor's
  homogenized API vocabulary: `voice` / `language` / `speed` / `steps`).
- Added a test suite for the language mapping.

## 0.1.3 (2026-06-01)

- Fixed PyPI dependency name: `pipecat` -> `pipecat-ai`
- Fixed wheel packaging (hatchling packages config)

## 0.1.1 (2026-06-01)

- Fixed PyPI dependency name: `pipecat` -> `pipecat-ai`

## 0.1.0 (2026-03-27)

- Initial release
- Lokutor TTS service with WebSocket-based streaming
- Support for EN, ES, FR, PT, KO languages
- Multiple voices: M1-M5 (male) and F1-F5 (female)
- Automatic reconnection with exponential backoff
- Metrics tracking
- Full frame lifecycle management
