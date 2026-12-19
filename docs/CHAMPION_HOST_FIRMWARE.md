# Champion host-first firmware (experimental)

## Scope and pinned base

This profile is for the M5Stack K151 / CoreS3 hardware only. It is an
**opt-in** build of the last successfully compiled V4 kid-dialogue baseline
(`755c0ff4bc56813c72a02d62ac18f671643b943b`); the default board profile is unchanged.
The Japanese upstream (`ciniml/stackchan-idf`) and our main branch were checked
on 2026-12-19 and both pointed to
`34ad86d375646e47e25594df9b9308fdca0512dc`. There is no newer direct
upstream main commit to merge. The factory M5Stack firmware v1.6.2 and
[community v2.1.0](https://github.com/stack-chan/stack-chan/releases/tag/v2.1.0)
are different codebases/boot layouts; do not merge or flash their components
blindly.

The factory [Opus/AEC scheduling fix](https://github.com/m5stack/StackChan/pull/145)
is relevant, but this fork already pins its XiaoZhi encoder and decoder tasks
to core 1 and allocates their stacks in PSRAM. Do not copy the factory patch
into this different audio path without measured starvation/failures.
The community firmware's new WebRTC/MOD features are promising for a future
transport adapter, not prerequisites for this profile.

## Changes and build

The optional profile retains the CoreS3 board's camera, conversations, I2S,
touch, servo implementation, BLE/RTP, ADR-001 partition layout, bootloader
and recovery. It removes the unused Japanese WakeNet ASR and the HMM/sano
TTS engines (which have existing compiled stubs); Persian speech is produced
on the host. Existing V4 prerecorded clips remain a fallback; no camera/face
AI is added to the ESP32. No claim is made yet about actual RAM or latency
improvement. The previous flash-full face-detector experiment is deliberately
excluded.

Build with the same pinned ESP-IDF **5.5.5** toolchain. Generate the offline
clips using the existing workflow in `.github/workflows/champion-cores3.yml` or
a local voice file/model first; see its commands. Run:

```sh
make set-target BOARD=cores3 PROFILE=champion-host
make build BOARD=cores3 PROFILE=champion-host
make recovery-build BOARD=cores3
make pack BOARD=cores3 PROFILE=champion-host
```

The main and package directories are isolated:
`build-cores3-champion-host/` and `release/cores3-champion-host/`. Recovery
retains its own unchanged `recovery/build-cores3/` directory. CI on the
firmware profile feature branch uses this profile, verifies the effective
Kconfig values, and uploads a separately named artifact. CI manual runs can
select the profile.

Do not flash an experimental or failed artifact. A normal CoreS3 **16 MB**
boot map alone does not establish hardware or partition compatibility.
Keep a factory backup and a verified recovery route. No firmware upload
or change to the physical device was performed.

## Connect a host using the existing XiaoZhi adapter

1. Start the compatible Champion host server on a trusted local network.
   Find its LAN IP address (not 127.0.0.1), or local DNS name resolving on the
   robot. Laptop network/firewall must permit only the intended host service.
2. On the robot use its existing local settings page
   (`http://stackchan-XXXXXX.local/` or actual IP), or the supported
   BLE settings UI. Set operation mode **Conversation** (2), and
   provider **XiaoZhi** (2), not Gemini.
3. Enter the complete XiaoZhi URL, e.g.
   `ws://<host-lan-ip>:<port>/xiaozhi/v1/`, matching the host server's
   listening port. If available, use `wss://` and a trusted certificate
   whose hostname matches. Plain WS sends audio and the token without
   encryption, so use only a trusted isolated LAN, not a public/guest
   network or port forwarding.
4. Set `xiaozhi-token` to the server's *device* token if required. It is not
   an OpenAI or Gemini key. Do not commit any token, Wi-Fi secret, or
   personal recording. Save and restart when asked.
5. The existing V4 local **PLAY** page yields the XiaoZhi session and mic
   intentionally; it is not the host-game UI. Return to the Conversation
   screen for initial streaming tests. A future adapter can expose new
   game events and tile state without rebuilding the host game logic.

The existing client transmits 16 kHz mono Opus audio (60 ms packets),
receives Opus audio, and recognizes XiaoZhi control/MCP messages.
It is not a generic JSON WebSocket client. The host implementation must
match the handshake, Opus/control framing and cancellation behavior.
The existing camera endpoint `GET /api/camera/capture` is an authenticated
(if a settings password is configured), one-shot raw RGB565BE frame with
`X-Frame-Width`, `X-Frame-Height` and `X-Frame-Format` headers. The
resident VGA camera and render/I2C quiescing make it unsuitable to assume
real-time streaming. Validate first using a host webcam, then separately
measure the robot's capture path before adapting it. Do not poll continuously
or bypass capture arbitration.

## Acceptance checklist

- Host-only tests pass, actual CoreS3 firmware and recovery compile, and
  packaging fits the unchanged ADR-001 partition.
- Record application size vs the V4 baseline (4.87 MiB). Measure heap and
  largest internal DMA block on the real device; ASR/HMM removals alone
  do not prove enough headroom.
- First run with a test microphone/recorded adult speech, not a child's data.
  Confirm host reconnect, audio/session stop, ordinary standby, and no
  unexpected recording. Confirm host token errors are visible.
- Compare source WAV on Mac before playing on the speaker; measure first
  audio latency, stalling and drop counters (do not assume factory bug same).
- Confirm local touch, display, speaker, mic, camera, servo limits and power
  behavior on K151 with the device safely clear of people and objects.
- Only then test child-directed Persian and games with supervision.

Switching hosts should mean changing the configured URL/device token, not
compiling alone. No cloud API key is needed for local test functions.
