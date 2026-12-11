# VoiceVault

Free, fully local speech-to-text with a searchable history of everything you say.

* **Runs on your device.** No cloud, no API keys, no accounts, no telemetry. Audio never leaves your machine.
* **More accurate than plain Whisper on English.** The default engine is NVIDIA Parakeet TDT 0.6B, which runs on a plain CPU. Whisper large-v3-turbo is included for 99 languages.
* **Measured, not assumed.** `voicevault eval` scores every engine and every pipeline step on a public test set and on your own clips.

> Status: **Phase 1 of 5** (engines, `transcribe`, `eval`). Recording, the searchable vault, the web UI, phone access and installers come next. See the [Roadmap](#roadmap).

## Quick start (from source, for now)

```bash
git clone <this repo> && cd voicevault
uv sync                     # CPU engines (Parakeet, Qwen3-ASR)
uv sync --extra gpu         # + Whisper with NVIDIA CUDA libraries
uv run voicevault doctor    # shows hardware, models and folders
uv run voicevault transcribe meeting.m4a            # prints text
uv run voicevault transcribe talk.mp3 -f srt -o talk.srt
uv run voicevault transcribe ./recordings/ -f md    # a whole folder
```

Models download once on first use (with a progress bar and SHA-256 check) into your user cache folder. Fetch them ahead of time with `voicevault download parakeet-v2 silero-vad`.

## Engines

| Name | Model | Languages | Runs on | Notes |
|---|---|---|---|---|
| `parakeet-v2` (**default**) | NVIDIA Parakeet TDT 0.6B v2, int8 ONNX | English | CPU | Word timestamps and confidences, punctuation |
| `parakeet-v3` | NVIDIA Parakeet TDT 0.6B v3, int8 ONNX | 25 European | CPU | |
| `qwen3-asr-0.6b` | Alibaba Qwen3-ASR 0.6B, int8 ONNX | 30 + 22 Chinese dialects | CPU | Native hotword biasing; no word timestamps |
| `whisper-turbo` | OpenAI Whisper large-v3-turbo (CTranslate2) | 99 | CUDA GPU or CPU | Vocabulary via prompt |

`--engine auto` (the default) uses Parakeet v2 for English and Whisper for everything else. To override it, set `engine = "..."` in `config.toml` (its path is shown by `voicevault doctor`).

### How a recording is processed

1. Decoded with ffmpeg to 16 kHz mono.
2. Loudness normalized.
3. **Silero VAD** finds the speech, so silence never reaches the model. That's where Whisper-style hallucinations come from.
4. Speech is packed into chunks of 25 s or less, cut at pauses. A single run of speech longer than that is split with 2 s of overlap, and the words both chunks heard are merged once.
5. The engine transcribes each chunk, and words are regrouped into timestamped sentences with confidences.

### Custom vocabulary

Put names and jargon, one per line, in `hotwords.txt` in the config folder. Qwen3-ASR and Whisper use them natively. Parakeet ONNX has no hotword support yet.

## Accuracy

Results from `voicevault eval` on an RTX 2050 laptop (i5-11260H, 8 GB RAM), 100 LibriSpeech test-clean utterances spread over the whole set. Lower WER is better. "Speed" is seconds of audio per second of processing, including VAD.

<!-- EVAL-RESULTS -->

Re-run it on your machine and your own voice:

```bash
voicevault eval --clips ./my-clips    # folder of audio files, each with a same-named .txt transcript
```

## Privacy

Everything runs locally. The only network traffic is the one-time model download from Hugging Face (and, if you run `eval`, the LibriSpeech test file). No telemetry, no analytics.

## Models, licenses and attributions

| Model | License | Source |
|---|---|---|
| NVIDIA Parakeet TDT 0.6B v2 / v3 | CC-BY-4.0 | [nvidia/parakeet-tdt-0.6b-v2](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v2), [v3](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3); ONNX export by [k2-fsa/sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) |
| Alibaba Qwen3-ASR 0.6B | Apache-2.0 | [Qwen/Qwen3-ASR-0.6B](https://huggingface.co/Qwen/Qwen3-ASR-0.6B); ONNX export by k2-fsa/sherpa-onnx |
| OpenAI Whisper large-v3-turbo | MIT | [openai/whisper-large-v3-turbo](https://huggingface.co/openai/whisper-large-v3-turbo); CTranslate2 conversion [dropbox-dash/faster-whisper-large-v3-turbo](https://huggingface.co/dropbox-dash/faster-whisper-large-v3-turbo) |
| Silero VAD | MIT | [snakers4/silero-vad](https://github.com/snakers4/silero-vad) |
| LibriSpeech (eval only) | CC-BY-4.0 | [openslr.org/12](https://www.openslr.org/12) |

Models considered and left out:
* **Cohere Transcribe**: gated download (requires an account).
* **NVIDIA Nemotron 3.5 Transcribe**: a 30B mixture-of-experts model (about 4B parameters active), too large for typical laptops.
* **IBM Granite Speech 2B** and **NVIDIA Canary-Qwen 2.5B**: freely licensed but need a larger GPU, and NeMo/PyTorch.

## Roadmap

1. ✅ Engine layer, `transcribe`, `eval`
2. `record`, plain-file vault (`YYYY/MM/DD/<time>_<device>.{opus,md,json}`), SQLite FTS5 search
3. Local web UI
4. Phone access (local HTTPS, Tailscale, upload fallback)
5. Installers, standalone binaries, CI
6. Later: push-to-talk dictation hotkey

## License

MIT. See [LICENSE](LICENSE).
