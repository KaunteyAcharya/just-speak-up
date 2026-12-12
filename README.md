# VoiceVault

Free, fully local speech-to-text with a searchable history of everything you say.

* **Runs on your device.** No cloud, no API keys, no accounts, no telemetry. Audio never leaves your machine.
* **More accurate than plain Whisper on English.** The default engine is NVIDIA Parakeet TDT 0.6B, which runs on a plain CPU. Whisper large-v3-turbo is included for 99 languages.
* **Measured, not assumed.** `voicevault eval` scores every engine and every pipeline step on a public test set and on your own clips.

![VoiceVault web UI](docs/screenshot.png)

## Install

**Windows** (PowerShell):

```powershell
irm https://raw.githubusercontent.com/OWNER/voicevault/main/install.ps1 | iex
```

**macOS / Linux**:

```bash
curl -LsSf https://raw.githubusercontent.com/OWNER/voicevault/main/install.sh | sh
```

The installers set up [uv](https://docs.astral.sh/uv/), install VoiceVault as a command (with NVIDIA GPU support when a GPU is found), and download the default model (about 660 MB, once). No admin rights needed.

Other ways:
* **With uv or pipx:** `uv tool install voicevault` or `pipx install voicevault`. Add `[gpu]` for CUDA Whisper, `[whisper]` for CPU Whisper, `[eval]` to run benchmarks.
* **Standalone binary:** download a zip for Windows, macOS (Apple Silicon) or Linux from [Releases](../../releases). No Python needed. Whisper runs on CPU in the binary; use the pip install for GPU.
* **From source:** `git clone`, then `uv sync --extra gpu` and `uv run voicevault doctor`.

## Quick start

```bash
voicevault doctor                                # hardware, models and folders
voicevault serve                                 # web UI in your browser
voicevault transcribe meeting.m4a                # prints text
voicevault transcribe talk.mp3 -f srt -o talk.srt
voicevault transcribe ./recordings/ -f md        # a whole folder
```

### Which engine for your computer

| Your hardware | Use | Expect |
|---|---|---|
| Any laptop or desktop, English | `parakeet-v2` (default) | about 10× real time on a 4-core CPU; 1 GB RAM |
| NVIDIA GPU with 4 GB or more, any language | `whisper-turbo` | fast on GPU; about 1× real time on CPU |
| CPU only, non-English | `parakeet-v3` (European languages) or `qwen3-asr-0.6b` | 2–5× real time |
| Apple Silicon | `parakeet-v2`, or `qwen3-asr-0.6b` for other languages | CPU via ONNX |

8 GB of RAM is enough for every engine. Set your choice with `engine = "..."` in `config.toml`.

### Your voice vault

```bash
voicevault record -t idea                  # live level meter; press Enter to stop; saved + transcribed
voicevault transcribe memo.m4a --save      # add an existing recording
voicevault search "budget review" --since 7d -t work
voicevault list                            # newest entries
voicevault show last                       # timestamped transcript
voicevault export last -f srt -o talk.srt  # or: export --all -f md -o backup/
voicevault tag last todo --remove idea
voicevault delete <id>
```

Everything is stored as plain files in `~/VoiceVault` (set `vault = "..."` in `config.toml`):

```
VoiceVault/2026/12/11/2026-12-11T16-54-53_laptop-eb4a.opus   audio, about 180 KB per minute
VoiceVault/2026/12/11/2026-12-11T16-54-53_laptop-eb4a.md     readable transcript with a YAML header
VoiceVault/2026/12/11/2026-12-11T16-54-53_laptop-eb4a.json   segments, timestamps, confidences
```

Each file name includes this device's id, so two devices never write the same file and sync tools never conflict. The search index (SQLite FTS5) lives in your local cache, not in the vault. It updates itself from the files, so every device keeps its own index (`voicevault reindex` rebuilds it).

### Web UI

```bash
voicevault serve        # opens http://localhost:8765 (or the next free port)
```

* A record button with a live level meter (or press Space).
* Drag-and-drop upload for voice memos, mp3, m4a, wav or video.
* A searchable history with tag filters.
* A transcript view: click any timestamp to play from there, edit lines in place (timestamps are kept), set a title and tags, copy, download or delete.

It listens only on this computer unless you pass `--lan`.

### From your phone

Phone browsers only allow the microphone on HTTPS pages, so VoiceVault offers three free ways in:

**1. Same Wi-Fi: `voicevault serve --lan`**

```bash
voicevault serve --lan
```

* Prints a **QR code**: scan it with the phone camera.
* Serves **HTTPS** with a certificate signed by a small certificate authority that VoiceVault creates on your computer. Nothing is sent anywhere.
* The first visit shows a browser warning. Tap *Advanced → Proceed*, which is enough on Android Chrome, or open **`/setup`** on the phone and install the certificate once (needed on iPhone) to remove the warning for good.
* Other devices need the **access key** that's built into the QR link. Once paired, the phone remembers it with a cookie. Without the key, anyone else on your Wi-Fi gets a "private" page, never your recordings. `--reset-key` logs out every phone.
* Windows: allow the firewall prompt for *Private networks* the first time.

**2. Anywhere: [Tailscale](https://tailscale.com) (free for personal use)**

* Install Tailscale on the computer and the phone, and sign in on both with the same account.
* Run `tailscale serve --bg 8765` (use the port VoiceVault printed) and open `https://<computer>.<tailnet>.ts.net` on the phone. Tailscale provides a real certificate, so there's no warning.
* Alternatively, `voicevault serve --lan` also prints your Tailscale address when Tailscale is running.

**3. No setup: upload**

Record in the phone's voice memo app and upload the file in the web UI. This works over plain HTTP too. On iPhone, use Voice Memos → Share → *Save to Files* first.

iPhone Safari can't play Ogg Opus, so the web UI automatically asks for an AAC (.m4a) copy. It's made on demand and cached outside your vault.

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
2. Short recordings go to the engine whole.
3. For longer ones, **Silero VAD** plus a loudness check drops true silence, which is where Whisper-style hallucinations come from.
4. The rest is packed into chunks cut at the quietest moments. Where there is no pause, chunks overlap by 2 s and the repeated words are merged once.
5. The engine transcribes each chunk, and words are regrouped into timestamped sentences with confidences.

### Custom vocabulary

Put names and jargon, one per line, in `hotwords.txt` in the config folder. Qwen3-ASR and Whisper use them natively. Parakeet ONNX has no hotword support yet.

## Accuracy

Results from `voicevault eval` on an RTX 2050 laptop (i5-11260H, 8 GB RAM), 100 LibriSpeech test-clean utterances spread over the whole set. Lower WER is better. "Speed" is seconds of audio per second of processing, including VAD.

| Engine | Variant | Test set | Clips | WER | Speed (× real time) |
|---|---|---|---:|---:|---:|
| parakeet-v2 | default | librispeech-clean | 100 | 2.15% | 2.4× |
| parakeet-v2 | default | long-form (~3 min) | 5 | 2.25% | 2.9× |
| parakeet-v2 | with loudness norm | librispeech-clean | 100 | 2.15% | 2.8× |
| parakeet-v2 | with loudness norm | long-form (~3 min) | 5 | 2.20% | 2.9× |
| parakeet-v2 | no VAD | librispeech-clean | 100 | 2.25% | 3.0× |
| parakeet-v2 | no VAD | long-form (~3 min) | 5 | 2.50% | 3.3× |
| parakeet-v3 | default | librispeech-clean | 100 | 2.64% | 2.8× |
| parakeet-v3 | default | long-form (~3 min) | 5 | 2.89% | 3.0× |
| qwen3-asr-0.6b | default | librispeech-clean | 100 | 2.89% | 1.9× |
| qwen3-asr-0.6b | default | long-form (~3 min) | 5 | 2.89% | 2.6× |
| whisper-turbo | default | librispeech-clean | 100 | 2.79% | 6.9× |
| whisper-turbo | default | long-form (~3 min) | 5 | 2.69% | 12.3× |

What the measurements decided:
* **Default engine: Parakeet v2.** It has the lowest English WER here and runs on a plain CPU.
* **Loudness normalization: off.** It made no measurable difference.
* **VAD: only for recordings longer than one chunk.** VAD steers cuts into pauses. Anything louder than -50 dBFS is kept even if VAD misses it, because Silero VAD missed most of the speech on a quiet laptop microphone.
* **Parakeet chunks: 12 s.** The int8 model dropped words in chunks of 20 s or more (long-form WER 5.6% at 25 s, 2.2% at 12 s).
* **-80 dBFS noise floor.** Stretches of exact digital silence made Parakeet return nothing for a whole chunk.

Speeds in this run are low because other jobs shared the CPU. On an idle machine, Parakeet runs at about 10–13× real time on this laptop.

Re-run it on your machine and your own voice:

```bash
voicevault eval --clips ./my-clips    # folder of audio files, each with a same-named .txt transcript
```

## Syncing between devices

The vault is plain files, and every file name carries the device id, so any file-sync tool works without conflicts. Point each device's `vault = "..."` at the synced folder; each device builds its own search index locally.

* **[Syncthing](https://syncthing.net)** (recommended): free, open source, device to device with no cloud. Share the `VoiceVault` folder between your computers. On Android use Syncthing-Fork.
* **Private git repo:** `git init` inside the vault, then commit and push on a schedule. Add `*.opus` to `.gitignore` if you only want transcripts in git.
* **A cloud drive** (OneDrive, Google Drive, Dropbox, iCloud): put the vault inside the synced folder. This sends your recordings to that provider, which goes against VoiceVault's local-only approach, so pick it knowingly.

Opus audio takes about 10 MB per hour of speech. Set `keep_audio = false` to keep only transcripts.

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
2. ✅ `record`, plain-file vault (`YYYY/MM/DD/<time>_<device>.{opus,md,json}`), SQLite FTS5 search
3. ✅ Local web UI
4. ✅ Phone access (local HTTPS, Tailscale, upload fallback)
5. ✅ Installers, standalone binaries, CI
6. Next: automatic language detection (switch to Whisper for Hindi and other languages)
7. Later: push-to-talk dictation hotkey, optional denoising (kept only if it lowers WER)

## Development

```bash
uv sync --extra gpu --extra eval --group dev
uv run pytest            # tests use fake engines; no model downloads
uv run ruff check voicevault tests
```

Releases: push a tag like `v0.2.0` and GitHub Actions builds the binaries and attaches them to a release.

## License

MIT. See [LICENSE](LICENSE).
