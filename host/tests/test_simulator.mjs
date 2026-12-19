import {test} from "node:test";
import assert from "node:assert/strict";
import {createClient, eventPayload, clipPath, summarizeEvent, validateResponse} from "../static/simulator.mjs";

test("event schema preserves Persian and booleans", () => {
  assert.deepEqual(eventPayload("start", "peekaboo"), {type:"start",game:"peekaboo"});
  assert.deepEqual(eventPayload("stop"), {type:"stop"});
  assert.deepEqual(eventPayload("touch", "red"), {type:"touch",color:"red"});
  assert.deepEqual(eventPayload("face", false), {type:"face",present:false});
  assert.deepEqual(eventPayload("speech", " آبی "), {type:"speech",text:"آبی"});
  assert.throws(() => eventPayload("face", "false"));
  assert.throws(() => eventPayload("start", "bad"));
  assert.throws(() => eventPayload("touch", "pink"));
  assert.throws(() => eventPayload("speech", " "));
  assert.throws(() => eventPayload("speech", "a".repeat(401)));
  assert.equal(summarizeEvent({type:"face",present:false}), "Face hidden");
});

test("clips cannot escape audio endpoint", () => {
  assert.equal(clipPath("bravo_red"), "/api/audio/bravo_red.wav");
  for (const clip of ["../../secret", "javascript:alert(1)", "http://example.test/x", "a/b", "", "a.wav", null])
    assert.equal(clipPath(clip), null);
});

test("validates response and doesn't conflate missing actions with success", () => {
  const valid = {state:{game:"colors"},actions:[]};
  assert.equal(validateResponse(valid), valid);
  for (const malformed of [null, {}, {state:{}}, {state:null,actions:[]}]) assert.throws(() => validateResponse(malformed));
});

test("same-origin client sends token, JSON payload, image and audio to prescribed endpoints", async () => {
  const calls = [];
  const fetchImpl = async (path, opts) => {
    calls.push([path, opts]);
    if (path.endsWith(".wav")) return new Response(new Uint8Array([0,1]), {headers:{"Content-Type":"audio/wav"}});
    return new Response(JSON.stringify({state:{},actions:[]}), {headers:{"Content-Type":"application/json"}});
  };
  const client = createClient("session/1", {fetchImpl,token:()=>"secret"});
  await client.get();
  await client.event(eventPayload("speech","قرمز"));
  await client.image(new File([new Uint8Array([0,1])],"sample.jpg",{type:"image/jpeg"}));
  await client.transcribe(new File([new Uint8Array([0,1])],"sample.wav",{type:"audio/wav"}));
  const blob = await client.audio("bravo");
  assert.equal(blob.type,"audio/wav");
  assert.deepEqual(calls.map(x=>x[0]), [
    "/api/session/session%2F1",
    "/api/session/session%2F1/event",
    "/api/session/session%2F1/image",
    "/api/session/session%2F1/audio",
    "/api/audio/bravo.wav",
  ]);
  assert.equal(calls[1][1].headers.get("Authorization"),"Bearer secret");
  assert.equal(calls[1][1].mode,"same-origin");
  assert.equal(JSON.parse(calls[1][1].body).text,"قرمز");
  assert.equal(calls[2][1].body.get("file").name,"sample.jpg");
  assert.equal(calls[2][1].headers.get("Content-Type"),null);
  await assert.rejects(() => client.audio("../escape"));
});

test("errors surface instead of being decoded as successful sessions", async () => {
  const fetchImpl = async () => new Response("denied", {status:401});
  await assert.rejects(() => createClient("s", {fetchImpl}).get(), err => err.status === 401);
  const timeoutFetch = async (_path, opts) => new Promise((_res, reject) => {
    opts.signal.addEventListener("abort", () => reject(new DOMException("abort", "AbortError")), {once:true});
  });
  await assert.rejects(() => createClient("s", {fetchImpl:timeoutFetch,timeout:10}).get(), /timed out/);
});

test("physical discovery and event acknowledgment don't fabricate game state or actions", async () => {
  const calls = [];
  const fetchImpl = async (path, opts) => {
    calls.push([path, opts]);
    const body = path === "/api/devices"
      ? {devices:[{session_id:"physical",ready:true,busy:false,game_active:true}]}
      : {accepted:true,session_id:"physical"};
    return new Response(JSON.stringify(body), {status:path === "/api/devices" ? 200 : 202});
  };
  const client = createClient("physical",{fetchImpl,token:()=>"test"});
  const devices = await client.devices();
  assert.equal(devices[0].ready,true);
  const response = await client.deviceEvent(eventPayload("start","colors"));
  assert.deepEqual(response,{accepted:true,session_id:"physical"});
  assert.equal(calls[1][0],"/api/devices/physical/event");
  assert.equal(calls[1][1].headers.get("Authorization"),"Bearer test");
});
