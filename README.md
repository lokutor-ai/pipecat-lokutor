# Pipecat Lokutor

Lokutor text-to-speech and speech-to-text services for [Pipecat](https://github.com/pipecat-ai/pipecat).

This package is maintained by Lokutor, the company that provides the service.
Get an API key at [app.lokutor.com](https://app.lokutor.com); API documentation is at
[docs.lokutor.com](https://docs.lokutor.com).

## Installation

```bash
pip install pipecat-lokutor
```

Or with uv:

```bash
uv add pipecat-lokutor
```

## Text-to-speech

`LokutorTTSService` streams speech over Lokutor's WebSocket (`wss://api.lokutor.com/ws/tts`).
Each sentence is one request, and every request carries the voice and the language.

```python
import os

from pipecat.transcriptions.language import Language
from pipecat_lokutor import LokutorTTSService

tts = LokutorTTSService(
    api_key=os.getenv("LOKUTOR_API_KEY"),
    settings=LokutorTTSService.Settings(
        voice="F1",              # F1-F5, M1-M5, or a cloned voice (clone_...)
        language=Language.EN,
    ),
)
```

Settings (all can be changed during a call with `TTSUpdateSettingsFrame`):

| Setting       | Default       | Description |
| ------------- | ------------- | ----------- |
| `voice`       | `"F1"`        | Voice slot `F1`-`F5` or `M1`-`M5` (each language has its own speaker in each slot), or one of your cloned voices (`clone_...`). |
| `language`    | `Language.EN` | Language of the text. Regional tags are sent as the base language, except the Spanish regions Lokutor has speakers for (`es-ES`, `es-MX`, `es-AR`, `es-CO`, `es-CL`, `es-PE`, `es-VE`, `es-PR`, `es-419`). |
| `temperature` | `None`        | How varied the delivery is, 0.1 to 1.0. `None` uses the server's default (0.3). |

Notes:

- Languages: `en`, `es`, `ca`, `gl`, `eu`, `pt`, `fr`, `it`, `de`, `nl`, `pl`, `ro`, `ru`
  ([current list](https://api.lokutor.com/languages)).
- Lokutor returns 44.1 kHz audio; the service resamples it to the pipeline's output rate.
- On an interruption the WebSocket is replaced, which stops the synthesis of the interrupted reply.
- The API key is sent in the `X-API-Key` header.
- `voice_id=` and `params=LokutorTTSService.InputParams(...)` from 0.3.x still work but are
  deprecated; `speed`, `steps` and `visemes` in `InputParams` are ignored.

### Expression tags

Lokutor's voices perform expression tags in the text: the sounds `[laugh]`, `[sigh]` and
`[breath]`, and eight emotion tags. They are plain text, so an LLM can write them in its reply
and `LokutorTTSService` sends them unchanged. See
[Expression tags](https://docs.lokutor.com/api-reference/expression-tags).

## Speech-to-text

`LokutorSTTService` streams audio to Lokutor's real-time recognizer (`wss://api.lokutor.com/ws/stt`)
and pushes interim and final transcripts. One model covers nine languages: `en`, `es`, `ca`,
`gl`, `eu`, `pt`, `fr`, `it`, `de`.

```python
from pipecat.transcriptions.language import Language
from pipecat_lokutor import LokutorSTTService

stt = LokutorSTTService(
    api_key=os.getenv("LOKUTOR_API_KEY"),
    settings=LokutorSTTService.Settings(
        language=Language.ES,             # None: detect the language
        keyterms=["Lokutor", "Pipecat"],  # optional custom vocabulary, up to 100
    ),
)
```

Notes:

- Audio is sent as 16 kHz mono. Input at another rate (8 kHz telephony, for example) is
  resampled first.
- Lokutor ends a session when it is asked for the final transcript, so the service sends `end`
  as soon as Pipecat's VAD reports that the user stopped speaking, reports the transcript
  finalized when the server confirms, and reopens the socket for the next utterance
  (`finalize_on_vad_stop=True`). Set it to `False` to rely on the server's own end-of-utterance
  detection (about 0.7 s of silence).
- Set `ttfs_p99_latency` to the value you measure for your setup with the
  [Pipecat STT benchmark](https://github.com/pipecat-ai/stt-benchmark).

## Pipeline

```python
pipeline = Pipeline([
    transport.input(),
    stt,
    user_aggregator,
    llm,
    tts,
    transport.output(),
    assistant_aggregator,
])
```

## Example

`examples/lokutor-voice-agent.py` is a voice agent with Lokutor STT, an OpenAI LLM and
Lokutor TTS.

```bash
pip install pipecat-lokutor "pipecat-ai[webrtc,runner]"

export LOKUTOR_API_KEY="your_lokutor_api_key"
export OPENAI_API_KEY="your_openai_api_key"

python examples/lokutor-voice-agent.py -t webrtc
```

Then open `http://localhost:7860/client/`.

## Tests

```bash
uv run --group dev pytest
```

The tests run against local fakes of Lokutor's endpoints and need no API key.

## Compatibility

Tested with Pipecat 1.17.0 and 1.18.0 (Python 3.12). Requires `pipecat-ai>=1.17.0`.

## License

BSD 2-Clause License. See `LICENSE` for details.
