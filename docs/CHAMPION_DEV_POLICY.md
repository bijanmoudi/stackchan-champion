# Champion: sustainable development policy and voice evaluation

## Goal
Responsive, natural Persian interaction for Ryan: reliable Peekaboo (face presence sequence), short-turn color learning, gentle uncertainty handling. The robot is a light peripheral; Champion Server is portable and preferably local-first.

## Usage policy
The ChatGPT Plus message/compute quotas are not a disclosed fixed token pool and this repository cannot read remaining rolling-5h or weekly quota. **Do not invent consumption or claim enforceable 25%/35% reserve.** Use manual checkpoints: one scoped engineering milestone per conversation, summarize results in GitHub, prefer Actions CI and existing tests over repeated model-driven iterations, pause non-critical work if user reports low quota. Development happens only when explicitly initiated or an actually configured scheduler is enabled; no assumption of continuous background agent execution. Keep default Instant for routine tasks, consider deeper reasoning only for complex integration decisions. No paid API/account subscriptions without approval.

## Evidence snapshot (2026-12-20)
- #7 head `9a5051ef`: CoreS3 package CI success, artifact `champion-host-cores3-firmware` (nonexpired at inspection), host C++ tests success. Not hardware validated.
- #8 initial head `9e3799cf`: Champion Host Tests matrix macOS/Linux/Windows success; Docker and Chromium browser smoke steps on Linux success; legacy JTTs Host Unit Tests failed because test_unit.cpp omitted `#include <algorithm>`.
- #8 fix `0ee33751`: added the missing include; CI result pending at time of writing, must be checked before saying all-green.
- Speech: previous Piper Mana generated WAV was rejected by user due to stress, rhythm, accent, naturalness and audible artifacts. It is not approved. Local Whisper Base had poor synthetic Persian recognition and may only be diagnostic.

## Voice research triage (do not substitute GitHub stars for listening)
1. `mallahyari/tiny-ava`: local CPU/browser ONNX model, Persian Parisa/Mana voices, sample WAVs and browser demo. Claimed fast inference; evaluate child's-dialogue prosody and licensing from actual audio. Note: this is a different model from the rejected Piper Mana.
2. `MohammadJRanjbar/ParsVoice-XTTS`: 2026 EMNLP corpus-based fine-tune; reported naturalness MOS 3.6/5, requires gated Hugging Face model access and speaker reference; CPML commercial restrictions. Attractive quality benchmark but higher resource complexity.
3. `fer000n/raydata-tts` / `mehdi-hf/pocket-tts-farsi-v2`: CPU local voice-cloning option, but noncommercial model license; verify pronunciation and user-provided/consented adult reference.
4. `ard9/Audio8-Persian-TTS`: experimental 0.6B model; own README reports still somewhat robotic prosody and MOS ~3.32, not a first production pick.

Next decision: compare existing sample clips on the same short Persian child-game scripts with a listening rubric (phoneme errors, stress, dialect, warmth, glitches), select a model for cached scripted phrases first. Do not select by WER alone or report unlistened samples as good. Use actual child speech only with explicit caregiver permission, and do not persist child audio/images.

## Release gates
No merges/flashes. Confirm fresh head CI, check physical Opus audio, mic echo, camera reliability, heap, jitter, reconnect, servo behaviour. Distinguish software simulation from physical performance. Keep persistent source-of-truth in PR descriptions / docs.
