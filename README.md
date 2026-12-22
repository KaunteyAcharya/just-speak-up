# JuSpeakUp

Free, fully local speech-to-text with a searchable history of everything you say.

* **Runs on your device.** No cloud, no API keys, no accounts, no telemetry. Audio never leaves your machine.
* **More accurate than plain Whisper on English.** The default engine is NVIDIA Parakeet TDT 0.6B, which runs on a plain CPU. European languages and Whisper large-v3-turbo (99 languages) are optional downloads.
* **Type with your voice anywhere.** Hold Ctrl+Alt (or click the floating bubble), speak, release: the text appears in whatever app you're using.
* **Local AI on top.** Meeting summaries with decisions and action items, and "what did I say about…?" answers that cite the exact recording, all on your own computer.
* **Measured, not assumed.** `juspeakup eval` scores every engine and every pipeline step on a public test set and on your own clips.

![JuSpeakUp web UI](docs/screenshot.png)

## Install

**Windows, the easy way:** download **[JuSpeakUp-Setup.exe](https://github.com/KaunteyAcharya/just-speak-up/releases/latest/download/JuSpeakUp-Setup.exe)**, double-click it, and click Install. No admin rights, no terminal. Ju then lives on your screen: hold **Ctrl+Alt** and speak to type in any app, or right-click Ju → *Open JuSpeakUp* for your recordings. The first start downloads the speech model once (about 650 MB).

> Windows may say *"Windows protected your PC"* because the installer isn't code-signed yet. Click **More info → Run anyway**. The installer is built by GitHub Actions straight from this repository's code.

**Windows** (PowerShell, installs the `juspeakup` command):

```powershell
irm https://raw.githubusercontent.com/KaunteyAcharya/just-speak-up/main/install.ps1 | iex
```

**macOS / Linux**:

```bash
curl -LsSf https://raw.githubusercontent.com/KaunteyAcharya/just-speak-up/main/install.sh | sh
```

The installers set up [uv](https://docs.astral.sh/uv/), install JuSpeakUp as a command (with NVIDIA GPU support when a GPU is found), and download the default model (about 660 MB, once). No admin rights needed.

Other ways:
* **With uv or pipx:** JuSpeakUp isn't on PyPI yet, so install it from GitHub: `uv tool install "juspeakup @ git+https://github.com/KaunteyAcharya/just-speak-up"` (or the same with `pipx install`). Write `juspeakup[gpu]` for CUDA Whisper, `juspeakup[whisper]` for CPU Whisper, `juspeakup[eval]` to run benchmarks.
* **Standalone binary:** download a zip for Windows, macOS (Apple Silicon) or Linux from [Releases](../../releases). No Python needed. Whisper's library (about 30 MB) is fetched from PyPI only if you choose Whisper, and runs on CPU there; use the uv install for GPU. Not every release has a macOS build; the installer script above works without one.
* **From source:** `git clone`, then `uv sync --extra gpu` and `uv run juspeakup doctor`.

## Quick start

```bash
juspeakup doctor                                # hardware, models and folders
juspeakup serve                                 # web UI in your browser
juspeakup transcribe meeting.m4a                # prints text
juspeakup transcribe talk.mp3 -f srt -o talk.srt
juspeakup transcribe ./recordings/ -f md        # a whole folder
```

### Which engine for your computer

| Your hardware | Use | Expect |
|---|---|---|
| Any laptop or desktop, English | `parakeet-v2` (default) | about 10× real time on a 4-core CPU; 1 GB RAM |
| NVIDIA GPU with 4 GB or more, any language | `whisper-turbo` | fast on GPU; about 1× real time on CPU |
| CPU only, non-English | `parakeet-v3` (European languages) or `qwen3-asr-0.6b` | 2–5× real time |
| Apple Silicon | `parakeet-v2`, or `qwen3-asr-0.6b` for other languages | CPU via ONNX |

8 GB of RAM is enough for every engine. Set your choice with `engine = "..."` in `config.toml`.

### Speak another European language

Click **English** in the top bar and choose **European languages**. Ju then works out which of 25 languages you are speaking. It asks before the one-time 670 MB download, and you can switch back any time. English alone stays the default because it's slightly more accurate there.

### Dictation: type with your voice in any app

```bash
juspeakup dictate                    # floating mic bubble + hold Ctrl+Alt to talk
juspeakup dictate -k ctrl_r          # hold Right Ctrl instead (or f9, ctrl+shift, ...)
juspeakup dictate --cleanup llm      # let the local AI tidy up what you said
```

* **Hold the hotkey**, speak, and let go. About a second later the text is typed where your cursor is, in Word, Gmail, Slack, VS Code or anything else.
* **Or click the bubble** to start and click again to stop. Drag it anywhere; right-click it to quit. On Windows, clicking it doesn't take focus away from the app you're typing in.
* Pressing another key while holding the hotkey (Ctrl+Alt+T, say) cancels, so your normal shortcuts keep working.
* Cleanup: `basic` (default) drops "um" and "uh" instantly. `llm` also applies your corrections ("Friday, no, Thursday" becomes "Thursday") and fixes punctuation, adding about 1 second. It never answers or acts on what you dictate; if its rewrite looks wrong, the basic version is used.
* Dictations are saved to the vault with the tag `dictation` (turn off with `--no-save` or `dictate_save = false`).
* The text is pasted through the clipboard (instant, any language), and your previous clipboard is restored. Set `dictate_method = "type"` for apps that block paste.

**On your phone:** open `/dictate` (the 🎙️ link in the web UI), then *Add to Home Screen*. Tap the red bubble, speak, tap again: the text is copied, ready to paste into WhatsApp, email or anything else. Phones don't let a web page type into other apps, so a system-wide bubble or keyboard would need a native app; it's on the roadmap.

### Local AI: summaries and "ask your recordings"

These use a language model running on your own computer through [Ollama](https://ollama.com) (free, MIT). One-time setup:

```bash
# install Ollama from https://ollama.com (Windows: winget install Ollama.Ollama), then:
ollama pull qwen3:4b-instruct      # Qwen3-4B-Instruct-2507, Apache-2.0, 2.5 GB
ollama pull nomic-embed-text       # search by meaning, Apache-2.0, 270 MB
juspeakup doctor                  # "Local AI: ready"
```

```bash
juspeakup summarize last                          # summary, key points, decisions, action items
juspeakup ask what did I decide about the launch date
juspeakup ask what did I say yesterday about the budget -t work
```

In the web UI, every recording has a **✨ Summarize** button, and the **✨ Ask** box answers questions with numbered citations. Click one to play that moment.

* **Summaries** are saved into the entry's `.json` and `.md` files. Long recordings are summarized in parts and then combined.
* **Ask** combines search by meaning ("money" finds "budget") with keyword search, then answers only from the passages it found. If the answer isn't in your recordings, it says so. Words like "yesterday", "last week" or "past 3 days" narrow the dates.
* On this laptop (RTX 2050, 4 GB) a meeting summary takes about 10–20 s and an answer about 5–10 s. The first request after a while takes longer while the model loads.
* Any OpenAI-compatible local server works too (llama.cpp `llama-server`, LM Studio): set `llm_provider = "openai"`, `llm_url` and `llm_model` in `config.toml`.
* Small local models are good but not perfect. That's why answers always link to the source.

### Your voice vault

```bash
juspeakup record -t idea                  # live level meter; press Enter to stop; saved + transcribed
juspeakup transcribe memo.m4a --save      # add an existing recording
juspeakup search "budget review" --since 7d -t work
juspeakup list                            # newest entries
juspeakup show last                       # timestamped transcript
juspeakup export last -f srt -o talk.srt  # or: export --all -f md -o backup/
juspeakup tag last todo --remove idea
juspeakup delete <id>
```

Everything is stored as plain files in `~/JuSpeakUp` (set `vault = "..."` in `config.toml`):

```
JuSpeakUp/2026/12/11/2026-12-11T16-54-53_laptop-eb4a.opus   audio, about 180 KB per minute
JuSpeakUp/2026/12/11/2026-12-11T16-54-53_laptop-eb4a.md     readable transcript with a YAML header
JuSpeakUp/2026/12/11/2026-12-11T16-54-53_laptop-eb4a.json   segments, timestamps, confidences
```

Each file name includes this device's id, so two devices never write the same file and sync tools never conflict. The search index (SQLite FTS5) lives in your local cache, not in the vault. It updates itself from the files, so every device keeps its own index (`juspeakup reindex` rebuilds it).

### Web UI

```bash
juspeakup serve        # opens http://localhost:8765 (or the next free port)
```

* **Home:** ask Ju anything, today's numbers (minutes spoken, words, voice typing, questions asked, streak), this week at a glance, what you talk about, and, with AI on, the to-dos and dates Ju heard.
* **Recordings:** a record button with a live level meter (or press Space), drag-and-drop upload for voice memos, mp3, m4a, wav or video, and a searchable history with tags, pins, topics and collections.
* **Topic pages:** type or click a topic or project and Ju pulls every recording about it, even ones that say it in other words, into one list. Untick strays, then summarize it all (where it stands, decisions, open to-dos, how it developed) or save it as one Markdown file.
* **Learns your words:** correct a name in a transcript and Ju offers to write it your way from then on (kept in Settings, *My words*).
* **A transcript view:** read it as plain text, click a line to play from there, edit, set a title and tags, summarize, copy or download.
* **Clean up:** select many recordings and delete them (with Undo) or remove just their audio and keep the text, or use one-click rules like "remove audio older than a month". Audio is about 180 KB per minute; text about 2 KB per recording. Pinned recordings are never touched.
* **Make Ju yours:** six Ju personalities (colours), five fonts, light or dark, About you (what Ju should know about you), Ju's voice and speaking speed, and a short tour on first run.

It listens only on this computer unless you pass `--lan` or pair a phone.

### Updates and problems

* The installed Windows app tells you when a new version is out. **Update now** downloads the installer from this repository, checks it against the checksum GitHub publishes, installs it and reopens. *Settings → Updates* has **Check now** and the off switch.
* **Report a problem** (click the JuSpeakUp name, or in Settings) writes a short report: version, computer and recent errors, no recordings or transcripts. You see all of it, and nothing is sent unless you paste it somewhere yourself.

### From your phone

Phone browsers only allow the microphone on HTTPS pages, so JuSpeakUp offers three free ways in:

**1. Same Wi-Fi: `juspeakup serve --lan`**

```bash
juspeakup serve --lan
```

* Prints a **QR code**: scan it with the phone camera.
* Serves **HTTPS** with a certificate signed by a small certificate authority that JuSpeakUp creates on your computer. Nothing is sent anywhere.
* The first visit shows a browser warning. Tap *Advanced → Proceed*, which is enough on Android Chrome, or open **`/setup`** on the phone and install the certificate once (needed on iPhone) to remove the warning for good.
* Other devices need the **access key** that's built into the QR link. Once paired, the phone remembers it with a cookie. Without the key, anyone else on your Wi-Fi gets a "private" page, never your recordings. `--reset-key` logs out every phone.
* Windows: allow the firewall prompt for *Private networks* the first time.

**2. Anywhere: [Tailscale](https://tailscale.com) (free for personal use)**

* Install Tailscale on the computer and the phone, and sign in on both with the same account.
* Run `tailscale serve --bg 8765` (use the port JuSpeakUp printed) and open `https://<computer>.<tailnet>.ts.net` on the phone. Tailscale provides a real certificate, so there's no warning.
* Alternatively, `juspeakup serve --lan` also prints your Tailscale address when Tailscale is running.

**3. No setup: upload**

Record in the phone's voice memo app and upload the file in the web UI. This works over plain HTTP too. On iPhone, use Voice Memos → Share → *Save to Files* first.

iPhone Safari can't play Ogg Opus, so the web UI automatically asks for an AAC (.m4a) copy. It's made on demand and cached outside your vault.

Models download once on first use (with a progress bar and SHA-256 check) into your user cache folder. Fetch them ahead of time with `juspeakup download parakeet-v2 silero-vad`.

## Engines

| Name | Model | Languages | Runs on | Notes |
|---|---|---|---|---|
| `parakeet-v2` (**default**) | NVIDIA Parakeet TDT 0.6B v2, int8 ONNX | English | CPU | Word timestamps and confidences, punctuation |
| `parakeet-v3` | NVIDIA Parakeet TDT 0.6B v3, int8 ONNX | 25 European | CPU | |
| `qwen3-asr-0.6b` | Alibaba Qwen3-ASR 0.6B, int8 ONNX | 30 + 22 Chinese dialects | CPU | Native hotword biasing; no word timestamps |
| `whisper-turbo` | OpenAI Whisper large-v3-turbo (CTranslate2) | 99 | CUDA GPU or CPU | Vocabulary via prompt |

`--engine auto` (the default) uses Parakeet v2 for English and Whisper for everything else. To override it, set `engine = "..."` in `config.toml` (its path is shown by `juspeakup doctor`).

### How a recording is processed

1. Decoded with ffmpeg to 16 kHz mono.
2. Short recordings go to the engine whole.
3. For longer ones, **Silero VAD** plus a loudness check drops true silence, which is where Whisper-style hallucinations come from.
4. The rest is packed into chunks cut at the quietest moments. Where there is no pause, chunks overlap by 2 s and the repeated words are merged once.
5. The engine transcribes each chunk, and words are regrouped into timestamped sentences with confidences.

### Custom vocabulary

Put names and jargon, one per line, in `hotwords.txt` in the config folder. Qwen3-ASR and Whisper use them natively. Parakeet ONNX has no hotword support yet.

## Accuracy

Results from `juspeakup eval` on an RTX 2050 laptop (i5-11260H, 8 GB RAM), 100 LibriSpeech test-clean utterances spread over the whole set. Lower WER is better. "Speed" is seconds of audio per second of processing, including VAD.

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
juspeakup eval --clips ./my-clips    # folder of audio files, each with a same-named .txt transcript
```

## Talk to Ju

Open **Ask Ju**, then hold the 🎤 button (or the space bar) and ask out loud: *"When did we decide to move the launch?"* Ju answers only from your recordings, says it out loud, and links each answer to the exact moment you said it.

* Ju's voice is [Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M) (Apache-2.0), run on your computer by sherpa-onnx. It's a one-time 350 MB download the first time you turn it on; after that it works offline.
* **🔊 Ju speaks** reads every answer aloud; **▶ Listen** reads one. Esc stops it. A question you *asked* out loud is always answered out loud.
* Names from your recordings (Arjun, Priya…) are taught to the voice automatically, and numbers and dates are read as words.
* Cost: nothing while idle. While Ju talks, the processor works for about half as long as the sentence lasts.

## Syncing between devices

The vault is plain files, and every file name carries the device id, so any file-sync tool works without conflicts. Point each device's `vault = "..."` at the synced folder; each device builds its own search index locally.

* **[Syncthing](https://syncthing.net)** (recommended): free, open source, device to device with no cloud. Share the `JuSpeakUp` folder between your computers. On Android use Syncthing-Fork.
* **Private git repo:** `git init` inside the vault, then commit and push on a schedule. Add `*.opus` to `.gitignore` if you only want transcripts in git.
* **A cloud drive** (OneDrive, Google Drive, Dropbox, iCloud): put the vault inside the synced folder. This sends your recordings to that provider, which goes against JuSpeakUp's local-only approach, so pick it knowingly.

Opus audio takes about 10 MB per hour of speech. Set `keep_audio = false` to keep only transcripts.

## Privacy

Everything runs locally, including the AI features: the speech models run inside JuSpeakUp, and the language model runs in Ollama on your own computer (JuSpeakUp talks to it at 127.0.0.1). The companies that made the models never receive anything. No telemetry, no analytics. JuSpeakUp goes online only for these:

* **Downloading a model or library you asked for, once:** speech models and Ju's voice from Hugging Face, the AI models through Ollama, Whisper's library from PyPI.
* **Checking for updates, once a day:** it asks GitHub for the newest version number. Nothing about you is sent beyond what any web request shows, such as your IP address. Switch it off in Settings, or with `check_updates = false`. Updates are downloaded only when you press *Update now*.
* **Your phone, if you pair it:** phone and computer talk directly over your Wi-Fi or Tailscale.
* **`juspeakup eval`,** if you run it, fetches the LibriSpeech test file.

## Models, licenses and attributions

| Model | License | Source |
|---|---|---|
| NVIDIA Parakeet TDT 0.6B v2 / v3 | CC-BY-4.0 | [nvidia/parakeet-tdt-0.6b-v2](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v2), [v3](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3); ONNX export by [k2-fsa/sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) |
| Alibaba Qwen3-ASR 0.6B | Apache-2.0 | [Qwen/Qwen3-ASR-0.6B](https://huggingface.co/Qwen/Qwen3-ASR-0.6B); ONNX export by k2-fsa/sherpa-onnx |
| OpenAI Whisper large-v3-turbo | MIT | [openai/whisper-large-v3-turbo](https://huggingface.co/openai/whisper-large-v3-turbo); CTranslate2 conversion [dropbox-dash/faster-whisper-large-v3-turbo](https://huggingface.co/dropbox-dash/faster-whisper-large-v3-turbo) |
| Silero VAD | MIT | [snakers4/silero-vad](https://github.com/snakers4/silero-vad) |
| Qwen3-4B-Instruct-2507 (summaries, ask, cleanup; via Ollama) | Apache-2.0 | [Qwen/Qwen3-4B-Instruct-2507](https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507) |
| nomic-embed-text v1.5 (search by meaning; via Ollama) | Apache-2.0 | [nomic-ai/nomic-embed-text-v1.5](https://huggingface.co/nomic-ai/nomic-embed-text-v1.5) |
| Kokoro-82M v1.0 (Ju's voice) | Apache-2.0 | [hexgrad/Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M); ONNX export [csukuangfj/kokoro-multi-lang-v1_0](https://huggingface.co/csukuangfj/kokoro-multi-lang-v1_0) by k2-fsa/sherpa-onnx |
| Phosphor Icons 2.1 (interface icons) | MIT | [phosphor-icons/core](https://github.com/phosphor-icons/core); bundled in `web/static/icons` |
| Fluent Emoji, flat (a few emoji) | MIT | [microsoft/fluentui-emoji](https://github.com/microsoft/fluentui-emoji); bundled in `web/static/emoji` |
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
6. ✅ Push-to-talk dictation (hotkey + bubble, phone bubble), local AI summaries, ask-your-recordings with citations
7. ✅ Talk to Ju: ask out loud, Ju answers in its own voice (Kokoro, local)
8. ✅ Home page, topic pages with one summary across many recordings, clean up with Undo, personalities and fonts, faster spoken answers (streaming), snippets inside sentences
9. Next: record meetings (your mic plus the computer's sound, then summarize); fully automatic switching between English and other languages
10. Later: native Android keyboard/bubble for system-wide phone dictation, optional denoising (kept only if it lowers WER)

## Third-party notices

The standalone binaries bundle ffmpeg (from [imageio-ffmpeg](https://github.com/imageio/imageio-ffmpeg)), which is licensed under the GPL; its source is available at [ffmpeg.org](https://ffmpeg.org/download.html). Global hotkeys use [pynput](https://github.com/moses-palmer/pynput) (LGPL-3.0, used unmodified as a library). All other dependencies are MIT, BSD or Apache-2.0.

## Development

```bash
uv sync --extra gpu --extra eval --group dev
uv run pytest            # tests use fake engines; no model downloads
uv run ruff check juspeakup tests
```

Releases: push a tag like `v0.2.0` and GitHub Actions builds the binaries and attaches them to a release.

## License

MIT. See [LICENSE](LICENSE).
