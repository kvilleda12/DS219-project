import assert from "node:assert/strict";
import { test } from "node:test";

import { SpeechInput } from "../static/speech.mjs";
import { State, VoiceSession } from "../static/voice-session.mjs";

function setup() {
  const saved = [];
  const drafts = [];
  const states = [];
  const runs = [];
  const timers = new Map();
  let timerId = 0;
  let captureId = 0;
  let microphone = "off";
  let draftBlocksStart = false;

  class FakeRecognition {
    constructor() {
      runs.push(this);
    }
    start() {
      this.onstart();
    }
    stop() {
      this.stopped = true;
    }
    abort() {
      this.aborted = true;
    }
  }

  const voice = new VoiceSession({
    canStart: () => microphone === "active" && !draftBlocksStart,
    createId: () => `capture-${++captureId}`,
    onChange: () => states.push(voice.state),
    onComplete: (capture) => {
      saved.push(capture);
      speech.stop();
    },
    onDraft: (capture) => drafts.push(capture),
  });
  const speech = new SpeechInput(FakeRecognition, {
    onFinal: (text) => voice.receiveFinal(text),
    onInterim: (text) => voice.receiveInterim(text),
    onStatus: (status) => { microphone = status; },
    onError: (error) => voice.disable(error),
  }, {
    schedule: (callback) => {
      timers.set(++timerId, callback);
      return timerId;
    },
    cancel: (timer) => timers.delete(timer),
  });

  return {
    enable() {
      if (voice.enable()) speech.start();
    },
    disable() {
      speech.stop();
      voice.disable();
    },
    stop() {
      if (voice.beginStop()) speech.flush(() => voice.finish());
    },
    start() {
      if (!voice.start()) return false;
      speech.stop();
      speech.start();
      return true;
    },
    emit(parts, resultIndex = 0) {
      const results = parts.map(([transcript, isFinal = true]) =>
        Object.assign([{ transcript }], { isFinal }));
      runs.at(-1).onresult({ results, resultIndex });
    },
    runTimer() {
      const [id, callback] = timers.entries().next().value;
      timers.delete(id);
      callback();
    },
    setTypedDraft(present) { draftBlocksStart = present; },
    voice, speech, saved, drafts, states, runs, timers,
  };
}

test("ignores disabled and idle speech and requires a boundary-aware initial wake", () => {
  const fixture = setup();
  fixture.voice.receiveFinal("Hey Tortuga, this must stay private.");
  assert.equal(fixture.runs.length, 0);
  assert.equal(fixture.voice.state, State.DISABLED);
  fixture.enable();
  fixture.emit([
    ["I said hey Tortuga in a sentence."],
    ["Hey Tortugas, this is unrelated."],
    ["Hey Tortuga's shell is green."],
    ["Close Tortuga."],
    ["Unrelated", false],
  ]);
  assert.equal(fixture.voice.state, State.IDLE);
  assert.equal(fixture.voice.interim, "");
  assert.equal(fixture.voice.capture, null);
  assert.deepEqual(fixture.saved, []);
});

test("one finalized utterance can wake, capture content, and close", () => {
  const fixture = setup();
  fixture.enable();
  fixture.emit([
    ["  HEY,   tortuga! (x² + 2) equals 4. cLoSe–TORTUGA!"],
    ["Hey Tortuga. A late utterance. Close Tortuga."],
  ]);
  const [capture] = fixture.saved;
  assert.equal(capture.transcript, "(x² + 2) equals 4.");
  assert.ok(capture.started_at <= capture.ended_at);
  assert.equal(fixture.saved.length, 1);
  assert.deepEqual([...new Set(fixture.states)],
    [State.IDLE, State.RECORDING, State.FINALIZING, State.PROCESSING]);
  fixture.voice.finishProcessing();
  assert.equal(fixture.voice.state, State.IDLE);
});

test("preserves incidental phrases and strips repeated boundary commands", () => {
  const fixture = setup();
  fixture.enable();
  const wake = ["Hey Tortuga. Hey TORTUGA — Keep -5."];
  const middle = ["I said Close Tortuga to explain the controls. Hey Tortuga was written there."];
  fixture.emit([wake, ["Hey Tortuga!"], middle, ["Disclose Tortuga."]]);
  assert.equal(fixture.voice.state, State.RECORDING);
  fixture.emit([wake, ["Hey Tortuga!"], middle, ["Disclose Tortuga."],
    ["Another thought. Close Tortuga. Close TORTUGA!"]], 4);
  assert.equal(fixture.saved[0].transcript,
    "Keep -5. I said Close Tortuga to explain the controls. Hey Tortuga was written there. Disclose Tortuga. Another thought.");
  assert.equal(fixture.saved.length, 1);
});

test("empty and repeated commands submit nothing and leave listening enabled", () => {
  const fixture = setup();
  fixture.enable();
  fixture.emit([["“HEY, Tortuga!”"]]);
  assert.equal(fixture.voice.state, State.RECORDING);
  fixture.emit([["“HEY, Tortuga!”"], ["Hey Tortuga. Close Tortuga."]], 1);
  fixture.voice.finish();
  assert.equal(fixture.voice.state, State.IDLE);
  assert.equal(fixture.voice.enabled, true);
  assert.deepEqual(fixture.saved, []);
});

test("manual Start respects a text draft and Stop finalizes buffered audio once", () => {
  const fixture = setup();
  assert.equal(fixture.start(), false);
  fixture.enable();
  fixture.setTypedDraft(true);
  assert.equal(fixture.start(), false);
  fixture.emit([["Hey Tortuga, do not overwrite the draft."]]);
  fixture.setTypedDraft(false);
  const idleResult = fixture.runs[0].onresult;
  assert.equal(fixture.start(), true);
  assert.equal(fixture.start(), false);
  idleResult({ results: [Object.assign([{ transcript: "Previously idle speech" }], { isFinal: true })] });
  fixture.emit([["A half", false]]);
  assert.equal(fixture.voice.interim, "A half");
  fixture.stop();
  fixture.stop();
  assert.equal(fixture.runs[1].stopped, true);
  assert.equal(fixture.voice.state, State.FINALIZING);
  fixture.emit([["A finished thought."]]);
  fixture.runs[1].onend();
  assert.equal(fixture.saved[0].transcript, "A finished thought.");
  assert.equal(fixture.timers.size, 0);
  assert.equal(fixture.saved.length, 1);
});

test("manual Stop times out safely and keeps previously finalized speech", () => {
  const fixture = setup();
  fixture.enable();
  fixture.voice.start();
  fixture.emit([["Already final."], ["Some interim", false]]);
  fixture.stop();
  fixture.runTimer();
  assert.equal(fixture.saved[0].transcript, "Already final.");
  assert.equal(fixture.runs[0].aborted, true);
  assert.equal(fixture.timers.size, 0);
});

test("interim updates and removals never duplicate finalized results across restart", () => {
  const fixture = setup();
  fixture.enable();
  const wake = ["Hey Tortuga, First thought."];
  fixture.emit([[wake[0], false]]);
  assert.equal(fixture.voice.state, State.IDLE);
  fixture.emit([wake, ["second", false]]);
  assert.equal(fixture.voice.interim, "second");
  fixture.emit([wake, ["another second", false]], 1);
  assert.equal(fixture.voice.interim, "another second");
  fixture.emit([wake], 1);
  assert.equal(fixture.voice.interim, "");
  fixture.emit([wake], 0);
  fixture.runs[0].onerror({ error: "no-speech" });
  fixture.runs[0].onend();
  assert.equal(fixture.voice.state, State.RECORDING);
  assert.equal(fixture.saved.length, 0);
  fixture.runTimer();
  fixture.emit([["First thought."], ["Another thought. Close Tortuga."]]);
  assert.equal(fixture.saved[0].transcript, "First thought. First thought. Another thought.");
});

test("permission denial disables listening with a recoverable error", () => {
  const fixture = setup();
  fixture.enable();
  const run = fixture.runs[0];
  const lateEnd = run.onend;
  run.onerror({ error: "not-allowed" });
  lateEnd();
  assert.equal(fixture.voice.state, State.ERROR);
  assert.match(fixture.voice.message, /access was denied/);
  assert.equal(fixture.voice.enabled, false);
  assert.equal(fixture.timers.size, 0);
  assert.equal(fixture.voice.beginProcessing(), true);
  fixture.voice.finishProcessing();
  assert.equal(fixture.voice.state, State.DISABLED);
});

test("bounded restarts expose an error and retain a finalized draft", () => {
  const fixture = setup();
  fixture.enable();
  fixture.emit([["Hey Tortuga. Keep this in the draft."], ["ignore this", false]]);
  for (let attempt = 0; attempt < 3; attempt += 1) {
    fixture.runs.at(-1).onend();
    fixture.runTimer();
  }
  fixture.runs.at(-1).onerror({ error: "network" });
  fixture.runs.at(-1).onend();
  assert.equal(fixture.runs.length, 4);
  assert.equal(fixture.timers.size, 0);
  assert.equal(fixture.voice.state, State.ERROR);
  assert.match(fixture.voice.message, /could not connect/);
  assert.equal(fixture.drafts[0].transcript, "Keep this in the draft.");
  assert.equal(fixture.drafts[0].id, "capture-1");
});

test("disable and teardown cancel pending restarts and ignore late results", () => {
  const fixture = setup();
  fixture.enable();
  fixture.emit([["Hey Tortuga. Keep this."]]);
  const originalResult = fixture.runs[0].onresult;
  fixture.runs[0].onend();
  assert.equal(fixture.timers.size, 1);
  fixture.disable();
  originalResult({ results: [Object.assign([{ transcript: "Close Tortuga" }], { isFinal: true })] });
  assert.equal(fixture.voice.state, State.DISABLED);
  assert.equal(fixture.timers.size, 0);
  assert.equal(fixture.runs.length, 1);
  assert.equal(fixture.drafts[0].transcript, "Keep this.");
  assert.deepEqual(fixture.saved, []);
});

test("disabling during finalization keeps only finalized text for manual save", () => {
  const fixture = setup();
  fixture.enable();
  fixture.voice.start();
  fixture.emit([["Keep this."], ["Discard this", false]]);
  fixture.stop();
  fixture.disable();
  assert.equal(fixture.runs[0].aborted, true);
  assert.equal(fixture.timers.size, 0);
  assert.equal(fixture.drafts[0].transcript, "Keep this.");
  assert.deepEqual(fixture.saved, []);
});

test("network failure keeps voice paused until retry and disable beats processing", () => {
  const fixture = setup();
  fixture.enable();
  fixture.emit([["Hey Tortuga. Capture this. Close Tortuga."]]);
  assert.equal(fixture.voice.start(), false);
  fixture.voice.finishProcessing("Confirm the save to resume.");
  assert.equal(fixture.voice.state, State.ERROR);
  assert.equal(fixture.voice.enabled, true);
  assert.equal(fixture.voice.beginProcessing(), true);
  fixture.disable();
  assert.equal(fixture.voice.state, State.PROCESSING);
  fixture.voice.finishProcessing();
  assert.equal(fixture.voice.state, State.DISABLED);
});
