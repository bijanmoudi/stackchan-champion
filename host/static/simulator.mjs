// Transport helpers shared by browser controls and Node regression tests.
export const EVENT_TYPES = Object.freeze(["start", "stop", "touch", "face", "speech"]);

export function eventPayload(type, value) {
  switch (type) {
    case "start":
      if (value !== "colors" && value !== "peekaboo") throw new Error("Unknown game");
      return {type, game: value};
    case "stop":
      return {type};
    case "touch":
      if (!["red", "blue", "yellow"].includes(value)) throw new Error("Unknown color");
      return {type, color: value};
    case "face":
      if (typeof value !== "boolean") throw new Error("Face signal must be a boolean");
      return {type, present: value};
    case "speech":
      if (typeof value !== "string" || !value.trim() || value.length > 400) throw new Error("Enter a transcript of 1–400 characters");
      return {type, text: value.trim()};
    default:
      throw new Error("Unknown event type");
  }
}

export function clipPath(clip) {
  // Avoid path traversal and unintended external fetches, including forged
  // URLs in responses supplied by future speech adapters.
  if (typeof clip !== "string" || !/^[a-zA-Z0-9_-]{1,128}$/.test(clip)) return null;
  return "/api/audio/" + clip + ".wav";
}

export function validateResponse(data) {
  if (!data || !data.state || typeof data.state !== "object" || !Array.isArray(data.actions)) {
    throw new Error("Unexpected response from Champion Server");
  }
  return data;
}

export function summarizeEvent(evt) {
  if (!evt) return "Session state";
  if (evt.type === "start") return "Start " + evt.game;
  if (evt.type === "stop") return "Stop game";
  if (evt.type === "touch") return "Touch " + evt.color;
  if (evt.type === "face") return evt.present ? "Face visible" : "Face hidden";
  if (evt.type === "speech") return "Speech · " + evt.text;
  if (evt.type === "image") return "Analyze selected image";
  if (evt.type === "audio") return "Transcribe selected audio";
  return evt.type;
}

export function createClient(sessionId, {fetchImpl = globalThis.fetch, token = () => "", timeout = 10000} = {}) {
  const base = "/api/session/" + encodeURIComponent(sessionId);
  async function transport(path, options = {}, expected = "json", timeLimit = timeout) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeLimit);
    const headers = new Headers(options.headers || {});
    const accessToken = token();
    if (accessToken) headers.set("Authorization", "Bearer " + accessToken);
    if (expected !== "blob") headers.set("Accept", "application/json");
    try {
      const response = await fetchImpl(path, {...options, headers, signal:controller.signal,
        mode:"same-origin", cache:"no-store", credentials:"same-origin"});
      if (!response.ok) {
        const err = new Error(
          response.status === 401 || response.status === 403
            ? "Server access denied. Enter the configured access token."
            : "Server request failed (HTTP " + response.status + ")."
        );
        err.status = response.status;
        throw err;
      }
      if (expected === "blob") return await response.blob();
      const data = await response.json();
      return expected === "raw" ? data : validateResponse(data);
    } catch (error) {
      if (error.name === "AbortError") throw new Error("Server request timed out.");
      throw error;
    } finally { clearTimeout(timer); }
  }
  return {
    get: () => transport(base),
    devices: async () => {
      const data = await transport("/api/devices", {}, "raw");
      if (!Array.isArray(data?.devices)) throw new Error("Unexpected device list");
      return data.devices;
    },
    deviceEvent: async value => {
      const data = await transport("/api/devices/" + encodeURIComponent(sessionId) + "/event",
        {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(value)}, "raw");
      if (data?.accepted !== true || data.session_id !== sessionId) throw new Error("Device did not acknowledge command");
      return data;
    },
    event: value => transport(base + "/event", {
      method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(value)
    }),
    image: file => {
      const form = new FormData();
      form.append("file", file);
      return transport(base + "/image", {method:"POST",body:form}, "json", Math.max(timeout, 30000));
    },
    transcribe: file => transport(base + "/audio", {method:"POST", headers:{"Content-Type":"audio/wav"}, body:file}, "json", Math.max(timeout,30000)),
    audio: clip => {
      const path = clipPath(clip);
      if (!path) return Promise.reject(new Error("No valid audio clip available"));
      return transport(path, {}, "blob");
    }
  };
}
