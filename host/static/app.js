import {createClient, eventPayload, clipPath, summarizeEvent} from "./simulator.mjs";
const $ = id => document.getElementById(id);
const buttons = selector => [...document.querySelectorAll(selector)];
const stateFields = ["game", "phase", "round", "score", "target", "face_present"];
const maxEvents = 30;
let token = "";
let sessionId = newSessionId();
let activeDevice = "";
let lastSimulator = sessionId;
let state = {};
let expression = "neutral";
let audioClip = null;
let busy = false;
let activeAudio = null;
let audioGeneration = 0;
let client = makeClient();

function newSessionId() {
  const random = new Uint8Array(12);
  // getRandomValues is available on localhost and LAN HTTP, unlike randomUUID.
  crypto.getRandomValues(random);
  return "sim-" + Array.from(random, b => b.toString(16).padStart(2, "0")).join("");
}
function makeClient() { return createClient(sessionId, {token: () => token}); }
function setConnection(status, text) {
  const node = $("connection");
  node.textContent = text;
  node.dataset.state = status;
}
function setBusy(next) {
  busy = next;
  renderState();
}
function renderState() {
  stateFields.forEach(key => {
    const value = state[key];
    $(`state-${key}`).textContent = key === "face_present" && typeof value === "boolean"
      ? value ? "Visible" : "Hidden"
      : value === null || value === undefined || value === "" ? "—" : String(value);
  });
  const playingColors = state.game === "colors";
  const playingPeekaboo = state.game === "peekaboo";
  $("stop-game").disabled = busy || (!playingColors && !playingPeekaboo);
  $("device-select").disabled = busy;
  $("device-scan").disabled = busy;
  $("screen-colors").hidden = !playingColors;
  $("face").dataset.expression = expression;
  buttons("[data-game]").forEach(b => {
    b.setAttribute("aria-pressed", String(b.dataset.game === state.game));
    b.disabled = busy;
  });
  buttons("[data-color]").forEach(b => b.disabled = busy || !playingColors);
  buttons("[data-face]").forEach(b => {
    b.setAttribute("aria-pressed", String(state.face_present === (b.dataset.face === "true")));
    b.disabled = busy || !playingPeekaboo;
  });
  buttons("[data-speech]").forEach(b => b.disabled = busy || !state.game);
  $("speech-input").disabled = busy || !state.game;
  $("speech-form").querySelector("button").disabled = busy || !state.game;
  $("image-form").querySelector("button").disabled = busy || !playingPeekaboo;
  $("image-input").disabled = busy || !playingPeekaboo;
  $("audio-form").querySelector("button").disabled = busy || Boolean(activeDevice);
  $("audio-input").disabled = busy || Boolean(activeDevice);
  $("audio-enabled").disabled = Boolean(activeDevice);
  $("refresh").disabled = busy;
  $("restart").disabled = busy;
  $("token-form").querySelector("button").disabled = busy;
  $("replay").disabled = Boolean(activeDevice) || !audioClip || busy;
}

function stopAudio() {
  audioGeneration++;
  if (activeAudio) {
    activeAudio.element.pause();
    URL.revokeObjectURL(activeAudio.url);
    activeAudio = null;
  }
}
function stopIfActive(audio) {
  if (activeAudio?.element === audio) stopAudio();
}
async function playAudio(clip) {
  stopAudio();
  const generation = audioGeneration;
  $("audio-status").textContent = "Loading cached audio…";
  try {
    const blob = await client.audio(clip);
    if (generation !== audioGeneration) return;
    if (blob.size === 0 || !blob.type.startsWith("audio/")) throw new Error("Invalid audio clip");
    const url = URL.createObjectURL(blob);
    const element = new Audio(url);
    activeAudio = {element, url};
    element.addEventListener("ended", () => {
      if (generation !== audioGeneration) return;
      $("audio-status").textContent = "Cached audio played";
      stopIfActive(element);
    }, {once:true});
    element.addEventListener("error", () => {
      if (generation !== audioGeneration) return;
      $("audio-status").textContent = "Audio playback failed · text preview remains";
      stopIfActive(element);
    }, {once:true});
    await element.play();
    if (generation === audioGeneration) $("audio-status").textContent = "Playing cached audio";
  } catch (error) {
    if (generation !== audioGeneration) return;
    $("audio-status").textContent = error.status === 404
      ? "No cached audio available · text preview only"
      : error.name === "NotAllowedError"
        ? "Autoplay blocked · use Replay"
        : "Audio unavailable · text preview only";
    stopAudio();
  }
}
function applyResponse(data) {
  state = data.state;
  if (typeof state.expression === "string") expression = state.expression;
  if (state.game === "idle") {
    stopAudio();
    audioClip = null;
    $("utterance").textContent = "…";
    $("audio-status").textContent = activeDevice ? "Audio is played on the physical robot" : "Text preview only";
  }
  if (typeof data.transcript === "string") $("transcript").textContent = data.transcript;
  const spoken = [];
  for (const action of data.actions) {
    if (!action || typeof action !== "object") continue;
    if (action.type === "expression" && typeof action.value === "string") expression = action.value;
    if (action.type === "say" && typeof action.text === "string") {
      spoken.push(action.text);
      audioClip = !activeDevice && clipPath(action.clip) ? action.clip : null;
    }
  }
  if (spoken.length && !activeDevice) {
    $("utterance").textContent = spoken.join(" ");
    stopAudio();
    $("audio-status").textContent = audioClip ? "Cached clip: " + audioClip : "No audio clip · text preview only";
    if ($("audio-enabled").checked && audioClip) void playAudio(audioClip);
  }
  renderState();
}

function addLog(evt, data, elapsed) {
  $("empty-events")?.remove();
  const row = document.createElement("li");
  const heading = document.createElement("div");
  heading.className = "event-heading";
  const description = document.createElement("strong");
  description.textContent = summarizeEvent(evt);
  const duration = document.createElement("span");
  duration.textContent = Math.round(elapsed) + " ms · " + new Date().toLocaleTimeString();
  heading.append(description, duration);
  row.appendChild(heading);
  const details = document.createElement("p");
  details.className = "event-detail";
  details.textContent = [data.deviceAccepted ? "Accepted by physical device": "", data.state.game, data.state.phase,
    typeof data.vision?.present === "boolean" ? (data.vision.present ? "Face detected" : "No face detected") : "",
    ...data.actions.map(a => a.type)].filter(Boolean).join(" · ") || "No action returned";
  row.appendChild(details);
  const text = data.actions.filter(a => a.type === "say" && typeof a.text === "string").map(a => a.text).join(" ");
  if (text) {
    const speech = document.createElement("p");
    speech.className = "event-speech";
    speech.dir = "rtl";
    speech.lang = "fa";
    speech.textContent = text;
    row.appendChild(speech);
  }
  $("events").prepend(row);
  while ($("events").children.length > maxEvents) $("events").lastElementChild.remove();
}

function showError(message) {
  $("error").textContent = message;
  $("error").hidden = !message;
}
async function perform(evt, request) {
  if (busy) return;
  setBusy(true);
  showError("");
  const start = performance.now();
  try {
    const result = await request();
    applyResponse(result);
    setConnection("connected", "Connected");
    if (result.deviceAccepted) {
      $("device-status").textContent = "Physical command accepted · state may update asynchronously; Refresh to check.";
    }
    if (evt) addLog(evt, result, performance.now() - start);
  } catch (error) {
    if (!evt && error.status === 404) {
      state = {};
      setConnection("connected", "Ready · start a game");
    } else {
      const msg = error.status === 409 && activeDevice ? "Physical device busy or game inactive; wait or start a game."
        : error.status === 503 && evt?.type === "image"
        ? "Vision backend unavailable. Use the manual camera controls."
        : error.status === 503 && evt?.type === "audio" ? "Speech recognition backend unavailable. Use the transcript input."
        : error.message;
      showError(msg);
      setConnection("error", "Request failed");
      if (error.status === 401 || error.status === 403) $("connection-settings").open = true;
    }
  } finally { setBusy(false); }
}

function send(type, value) {
  try {
    const evt = eventPayload(type, value);
    return perform(evt, async () => {
      if (!activeDevice) return client.event(evt);
      await client.deviceEvent(evt);
      $("device-status").textContent = "Physical command accepted · refresh for current state.";
      // The physical transport acknowledges the command before speech completes;
      // keep resulting state separate from simulated immediate actions.
      await new Promise(resolve => setTimeout(resolve,200));
      try {
        return {...await client.get(), deviceAccepted:true};
      } catch {
        // A refresh failure must not imply the command was never accepted.
        return {state, actions:[], deviceAccepted:true};
      }
    });
  } catch (error) { showError(error.message); }
}

function refresh() { return perform(null, () => client.get()); }
async function scanDevices() {
  if (busy) return;
  setBusy(true);
  try {
    const devices = await client.devices();
    const select = $("device-select");
    select.replaceChildren(new Option("Browser simulator", ""));
    for (const device of devices) {
      if (!device || typeof device.session_id !== "string" || !device.ready) continue;
      const option = new Option("CoreS3 · " + device.session_id.slice(0,12) + (device.busy ? " (busy)" : ""), device.session_id);
      select.appendChild(option);
    }
    if ([...select.options].some(option => option.value === activeDevice)) select.value = activeDevice;
    else if (activeDevice) selectDevice("");
    $("device-status").textContent = devices.length ? devices.length + " connected device(s)." : "No ready physical devices found.";
  } catch (error) {
    $("device-status").textContent = error.status === 401 || error.status === 403
      ? "Physical discovery requires a configured server token."
      : "Device discovery unavailable.";
  } finally { setBusy(false); }
}
function selectDevice(id) {
  stopAudio();
  activeDevice = id;
  sessionId = id || lastSimulator;
  client = makeClient();
  state = {};
  expression = "neutral";
  audioClip = null;
  $("utterance").textContent = "…";
  $("audio-status").textContent = id ? "Audio is played on the physical robot" : "Text preview only";
  $("device-mode").textContent = id ? "PHYSICAL DEVICE" : "CHAMPION";
  $("device-status").textContent = id ? "Live physical device · commands will reach the robot." : "Simulator mode · no hardware commands.";
  $("audio-enabled").checked = false;
  $("clear").click();
  renderState();
}
$("device-scan").addEventListener("click", scanDevices);
$("device-select").addEventListener("change", evt => {
  selectDevice(evt.target.value);
  void refresh();
});
buttons("[data-game]").forEach(b => b.addEventListener("click", () => send("start", b.dataset.game)));
$("stop-game").addEventListener("click", () => send("stop"));
buttons("[data-face]").forEach(b => b.addEventListener("click", () => send("face", b.dataset.face === "true")));
buttons("[data-color]").forEach(b => b.addEventListener("click", () => send("touch", b.dataset.color)));
buttons("[data-speech]").forEach(b => b.addEventListener("click", () => send("speech", b.dataset.speech)));
$("speech-form").addEventListener("submit", evt => {
  evt.preventDefault();
  const input = $("speech-input");
  if (input.value.trim()) { void send("speech", input.value); input.value = ""; }
});
$("token-form").addEventListener("submit", evt => {
  evt.preventDefault();
  token = $("token-input").value.trim();
  $("token-input").value = "";
  void refresh();
});
$("image-form").addEventListener("submit", evt => {
  evt.preventDefault();
  const input = $("image-input");
  const file = input.files[0];
  if (!file) return showError("Select an image first.");
  if (!["image/jpeg","image/png","image/webp"].includes(file.type) || file.size > 768 * 1024) return showError("Choose JPEG, PNG or WebP under 768 KiB.");
  if (!busy) void perform({type:"image"}, () => client.image(file));
});
$("audio-form").addEventListener("submit", evt => {
  evt.preventDefault();
  const file = $("audio-input").files[0];
  if (!file) return showError("Select an audio recording first.");
  if (!file.name.toLowerCase().endsWith(".wav") || file.size > 512 * 1024) return showError("Choose a WAV under 512 KiB.");
  $("transcript").textContent = "";
  if (!busy) void perform({type:"audio"}, () => client.transcribe(file));
});
$("audio-enabled").addEventListener("change", () => {
  if (!$("audio-enabled").checked) {
    stopAudio();
    $("audio-status").textContent = "Text preview only";
  } else if (audioClip) void playAudio(audioClip);
});
$("replay").addEventListener("click", () => { if (audioClip) void playAudio(audioClip); });
$("refresh").addEventListener("click", refresh);
$("clear").addEventListener("click", () => {
  $("events").replaceChildren();
  const empty = document.createElement("li");
  empty.id = "empty-events";
  empty.className = "supporting";
  empty.textContent = "No interaction yet.";
  $("events").appendChild(empty);
});
$("restart").addEventListener("click", () => {
  if (busy) return;
  stopAudio();
  sessionId = newSessionId();
  lastSimulator = sessionId;
  $("device-select").value = "";
  selectDevice("");
  client = makeClient();
  state = {};
  expression = "neutral";
  audioClip = null;
  $("utterance").textContent = "…";
  $("audio-status").textContent = "Text preview only";
  $("transcript").textContent = "";
  $("audio-input").value = "";
  $("image-input").value = "";
  $("clear").click();
  renderState();
  void refresh();
});
window.addEventListener("pagehide", stopAudio);
renderState();
void refresh();
