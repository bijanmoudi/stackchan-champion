# Champion Server (host-first prototype)

A local-first development server for Persian play on StackChan CoreS3. Runs independently of the specific laptop and does not require Gemini, OpenAI, Azure, cloud accounts or API keys. The server owns the game state, voice adapters and face-presence inference. Current firmware connection is a XiaoZhi v1 WebSocket/Opus compatibility bridge. **This is a development candidate, not an accepted robot firmware release.**

## Quick start (macOS/Linux)

Clone this branch, then from its root:

```sh
bash host/run-local.sh --vision
```

For optional offline Persian audio, use `bash host/run-local.sh --vision --speech`. This downloads checksum-verified Mana weights (about 64 MB), installs Piper 1.8.0 in a separate private venv, and prepares all phrases. On macOS, install `brew install whisper-cpp opus` (if Homebrew is available) before adding `--speech` to also fetch the checksum-verified multilingual Whisper Base model (148 MB). Later runs detect these installations automatically. Windows/manual users may run `python scripts/setup_speech.py` and apply its printed environment variables. English-only Whisper models do not support this use case.

Open http://localhost:8765. The browser simulator can play Colors and Peekaboo with touch, mock face events and Persian text before any robot is connected. The optional image input accepts a local JPEG for face detection; a raw WAV upload can test actual speech recognition when configured. No camera or microphone automatically starts in the browser. The UI displays unavailable audio honestly until actual clips/engines are configured.

For Windows or manual setup (Python 3.12 recommended):

```sh
cd host
python -m venv .venv
# macOS/Linux: source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install -r requirements-vision.txt
python -m champion
```

Install libopus separately for the **physical audio protocol** (not needed for the browser text simulator): macOS `brew install opus`, Linux `sudo apt-get install libopus0`; Windows provide an appropriate libopus DLL using `CHAMPION_OPUS_LIB`. Native Mac mode is recommended for local model performance.

## LAN and moving to another laptop

On macOS/Linux:

```sh
bash host/run-local.sh --lan --vision
```

The script generates a persistent local random token in `host/.champion/token` (ignored by Git). Enter the same token in the browser's Connection settings and, eventually, in the robot's XiaoZhi settings. The device URL is `ws://<host-LAN-IP>:8765/xiaozhi/v1/`. The server and phone can be on the same trusted Wi-Fi. Obtain the actual IP from the laptop's network settings. The endpoint must be configurable, not compiled into the firmware. Do not expose this development HTTP/WS service to the public internet, forward its port or use it on an untrusted guest network; transport encryption and secure device provisioning are a later release gate. Close Conversation Mode on the robot to actually stop its microphone capture, even if server STOP discards samples.

To move hosts: clone the same branch and repeat setup. Copy only private adult voice recordings if required; generate a new token, then update the robot endpoint/token. Do not copy child audio/images. Mobile browsers are controllers, not always-on compute hosts. No automatic discovery is implemented yet.

## Docker Compose

Install Docker Engine/Desktop. From `host/`, copy `.env.example` to `.env`, set a private random token (24+ characters), then:

```sh
docker compose up --build -d
```

Default compose port is localhost-only. To accept a robot on a **trusted LAN**, set `CHAMPION_BIND=0.0.0.0` in the local .env. The container bundles Opus and OpenCV, with a named volume for audio assets. Local ASR/Piper binaries and models are not bundled; use native mode for speech initially. The container build has CI coverage but must be verified on the target laptop. No child recordings are intended to be persisted.

## Speech and voice selection

The `champion.speech.PHRASES` dict contains all Persian scripts. The preferred baseline is adult-recorded or vetted synthesized full sentences rather than per-turn cloud calls. The engine can read adult recordings from `.champion/audio/recordings/<clip>.wav`, normalizes to 16 kHz mono PCM16, and caches validated output. Never commit recordings of children, personal credentials or private model data. Use a multilingual Whisper model (not .en) for local transcription; recognition of toddler speech requires separate evaluation. Empty/ambiguous transcription is not a wrong color answer.

Optional environment variables (set on the host only):

| Name | Description |
|---|---|
| CHAMPION_AUDIO_DIR | Base recordings/cache folder (default .champion/audio) |
| CHAMPION_RECORDINGS_DIR | Adult WAV override directory |
| CHAMPION_CACHE_DIR | Generated clip cache |
| CHAMPION_PIPER_BIN / CHAMPION_PIPER_MODEL | Piper executable and local Persian ONNX model (with matching .json config) |
| CHAMPION_WHISPER_BIN / CHAMPION_WHISPER_MODEL | whisper.cpp CLI and local multilingual model |
| CHAMPION_INITIAL_GAME | peekaboo (default) or colors |
| CHAMPION_TOKEN | Private LAN auth token |

Example adult recording conversion:
```sh
ffmpeg -i voice.m4a -ar 16000 -ac 1 -c:a pcm_s16le .champion/audio/recordings/peekaboo_found.wav
```

To warm the cache after configuring the voice:
```sh
python -c 'from champion.speech import SpeechService, PHRASES; s=SpeechService(); [s.synthesize(k) for k in PHRASES]'
```

Listen to the reference `red`, `dali`, full Colors and Peekaboo clips on the laptop first. Test audible playback on the actual device next; unclear robot audio is not proof of poor TTS. This version uses a deterministic game state machine, **not** unrestricted LLM conversation.

## API (v0 prototype)

All /api routes require a Bearer token when CHAMPION_TOKEN is set. Session identifiers are opaque, state is in-memory and expires. Browser simulation and physical device sessions are separate.

- GET /health — process status.
- GET /api/session/{id} — current game state.
- POST /api/session/{id}/event — JSON: start {game:colors|peekaboo}, stop, touch {color:red|blue|yellow}, face {present:true|false}, speech {text:...}. Response state and actions. Connected device events are queued and processed asynchronously.
- GET /api/audio/{clip}.wav — normalized approved clip, 503 if voice unavailable.
- POST /api/session/{id}/audio — bounded raw PCM16 WAV; transcribe locally, then dispatch speech.
- POST /api/session/{id}/image — bounded multipart JPEG file; local detection, then dispatch presence.
- POST /api/session/{id}/frame — bounded raw VGA-compatible gray8 or RGB565BE with X-Frame-Width, X-Frame-Height and X-Frame-Format headers. This is a receiver, not an automatic camera poller.
- GET /api/devices — connected ready XiaoZhi sessions (no MAC addresses returned).
- POST /api/devices/{id}/event — authenticated async manual game event; 202 accepted, 409 busy, 404 absent.
- WS /xiaozhi/v1/ — authenticated XiaoZhi v1 hello + 16kHz mono raw Opus, voice events and basic supported expressions. Stop prevents host processing until restarted. Existing firmware does not yet transmit game-specific touch/face events; optional champion_event extension is a proposed adapter path.

## Tests

```sh
cd host
python -m pip install -r requirements-test.txt
python -m unittest discover -s tests -v
node --test tests/test_simulator.mjs
```

With browser installed optionally run `python -m pip install playwright`, `python -m playwright install chromium`, start the server, then `python tests/browser_smoke.py`. CI tests on Linux/macOS/Windows; Opus hardware/protocol tests need libopus, and optional vision tests need OpenCV. Production requirements are pinned at direct-dependency level.

## Firmware and acceptance gates

The fork's upstream ciniml/stackchan-idf main already matches its latest main commit. The separate official stack-chan Moddable/WASM simulator executes XS MOD archives, not ESP-IDF .bin; it is not proof of this fork's hardware behavior. The factory M5Stack v1.6.2 improvements are different code; its audio scheduling fix is not blindly cherry-picked. See the separate host-first CoreS3 profile PR for targeted size savings.

The existing GC0308 one-shot capture temporarily quiesces I2C and may interfere with UI/LED/touch. Do not run automatic camera polling yet. Use mock/host camera samples until a hardware-safe video transport and touch adapter are implemented. The Haar detector is a preliminary local face-presence detector, not identity recognition; false absence and child-face accuracy require consented bench testing. Servo calibration, audible Persian quality, microphone echo handling, actual bandwidth, free heap & DMA, reconnects and repeated gameplay still need physical testing, under adult supervision. Do not increase movement speed or flash unverified builds.

Current scope: two scripted games plus local voice adapters and server transport, with manual physical device events. Open-ended Persian conversation, automatic camera streaming, automatic discovery, physical color touch event adapter and final hardware acceptance remain follow-on milestones.
