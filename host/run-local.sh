#!/usr/bin/env bash
# macOS/Linux bootstrap. No keys, cloud calls or model downloads.
set -euo pipefail
cd "$(dirname "$0")"
host=127.0.0.1
requirements=requirements.txt
speech=0
for arg in "$@"; do
  case "$arg" in
    --lan) host=0.0.0.0 ;;
    --vision) requirements=requirements-vision.txt ;;
    --speech) speech=1 ;;
    *) echo "Usage: bash host/run-local.sh [--lan] [--vision] [--speech]" >&2; exit 2 ;;
  esac
done
python_bin="${PYTHON_BIN:-python3}"
"$python_bin" -c 'import sys; assert sys.version_info >= (3, 11), "Python 3.11+ required"'
if [[ ! -x .venv/bin/python ]]; then "$python_bin" -m venv .venv; fi
.venv/bin/python -m pip install -r "$requirements"
export CHAMPION_AUDIO_DIR="${CHAMPION_AUDIO_DIR:-$PWD/.champion/audio}"
if [[ "$speech" == 1 ]]; then
  args=()
  if command -v whisper-cli >/dev/null 2>&1; then args+=(--whisper-bin "$(command -v whisper-cli)"); fi
  .venv/bin/python scripts/setup_speech.py "${args[@]}"
fi
# Reuse verified models and binaries from earlier optional setup.
if [[ -x "$CHAMPION_AUDIO_DIR/venv/bin/piper" && -f "$CHAMPION_AUDIO_DIR/models/fa_IR-mana-medium.onnx" ]]; then
  export CHAMPION_PIPER_BIN="${CHAMPION_PIPER_BIN:-$CHAMPION_AUDIO_DIR/venv/bin/piper}"
  export CHAMPION_PIPER_MODEL="${CHAMPION_PIPER_MODEL:-$CHAMPION_AUDIO_DIR/models/fa_IR-mana-medium.onnx}"
fi
if command -v whisper-cli >/dev/null 2>&1 && [[ -f "$CHAMPION_AUDIO_DIR/models/ggml-base.bin" ]]; then
  export CHAMPION_WHISPER_BIN="${CHAMPION_WHISPER_BIN:-$(command -v whisper-cli)}"
  export CHAMPION_WHISPER_MODEL="${CHAMPION_WHISPER_MODEL:-$CHAMPION_AUDIO_DIR/models/ggml-base.bin}"
fi
if [[ "$host" == 0.0.0.0 && -z "${CHAMPION_TOKEN:-}" ]]; then
  mkdir -p .champion
  if [[ ! -s .champion/token ]]; then
    (umask 077; .venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(32))' > .champion/token)
  fi
  export CHAMPION_TOKEN="$(cat .champion/token)"
  echo 'LAN token saved privately to host/.champion/token; enter it in the dashboard and robot setup.'
fi
echo 'Open http://localhost:8765'
exec .venv/bin/python -m champion --host "$host"
