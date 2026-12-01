const RESTART_DELAYS = [250, 750, 1500];
const FINAL_RESULT_TIMEOUT = 2000;
const BLOCKING_ERRORS = {
  "not-allowed": "Microphone access was denied. Allow it in Chrome’s site settings and try again.",
  "service-not-allowed": "Chrome blocked the speech recognition service. Check your browser settings and try again.",
  "audio-capture": "Chrome could not access a microphone. Check your input device and try again.",
  "language-not-supported": "Chrome could not start English speech recognition. You can still type a note.",
};

export class SpeechInput {
  constructor(Recognition, callbacks, {
    schedule = (callback, delay) => setTimeout(callback, delay),
    cancel = (timer) => clearTimeout(timer),
  } = {}) {
    this.Recognition = Recognition;
    this.callbacks = callbacks;
    this.schedule = schedule;
    this.cancel = cancel;
    this.requested = false;
    this.run = null;
    this.restartTimer = null;
    this.restartCount = 0;
  }

  start() {
    if (this.requested) return;
    this.requested = true;
    this.restartCount = 0;
    this.startRun();
  }

  stop() {
    this.requested = false;
    this.cancel(this.restartTimer);
    this.restartTimer = null;
    if (this.run) this.endRun(this.run, true);
    this.callbacks.onStatus("off");
  }

  startRun() {
    if (!this.requested) return;
    this.callbacks.onStatus("starting");
    let recognition;
    try {
      recognition = new this.Recognition();
      recognition.lang = "en-US";
      recognition.continuous = true;
      recognition.interimResults = true;
    } catch {
      this.fail("Chrome could not start speech recognition. Try enabling listening again.");
      return;
    }

    const run = { recognition, finalCount: 0, flush: null, flushTimer: null, error: "" };
    this.run = run;
    recognition.onstart = () => {
      if (this.run === run) this.callbacks.onStatus("active");
    };
    recognition.onresult = (event) => this.receiveResults(run, event);
    recognition.onend = () => this.endRun(run);
    recognition.onerror = ({ error }) => {
      if (this.run !== run) return;
      if (Object.hasOwn(BLOCKING_ERRORS, error)) {
        this.fail(BLOCKING_ERRORS[error]);
      } else {
        run.error = error;
      }
    };

    try {
      recognition.start();
    } catch (error) {
      if (error.name === "NotAllowedError" || error.name === "SecurityError") {
        this.fail(BLOCKING_ERRORS["not-allowed"]);
      } else {
        this.endRun(run, true);
      }
    }
  }

  receiveResults(run, { results }) {
    if (this.run !== run) return;
    // Each run returns its accumulated finals followed by the current interim hypotheses.
    let index = run.finalCount;
    while (index < results.length && results[index].isFinal) {
      const transcript = results[index][0].transcript;
      index += 1;
      run.finalCount = index;
      if (transcript.trim()) {
        this.restartCount = 0;
        this.callbacks.onFinal(transcript);
        if (this.run !== run) return;
      }
    }
    const interim = [];
    for (; index < results.length; index += 1) {
      interim.push(results[index][0].transcript);
    }
    this.callbacks.onInterim(interim.map((text) => text.trim()).join(" "));
  }

  flush(onDone) {
    const run = this.run;
    if (!run) {
      onDone();
      return;
    }
    if (run.flush) return;
    run.flush = onDone;
    run.flushTimer = this.schedule(() => this.endRun(run, true), FINAL_RESULT_TIMEOUT);
    try {
      // Stop collecting audio and give Chrome a chance to finalize speech it already heard.
      run.recognition.stop();
    } catch {
      this.endRun(run, true);
    }
  }

  endRun(run, abort = false) {
    if (this.run !== run) return;
    this.run = null;
    this.cancel(run.flushTimer);
    const recognition = run.recognition;
    recognition.onstart = recognition.onresult = recognition.onerror = recognition.onend = null;
    if (abort) {
      try {
        recognition.abort();
      } catch {
        // The browser may already have disconnected.
      }
    }
    this.callbacks.onInterim("");
    if (!this.requested) return;

    run.flush?.();
    if (!this.requested) return;
    const delay = run.flush ? RESTART_DELAYS[0] : RESTART_DELAYS[this.restartCount++];
    if (delay === undefined) {
      this.fail(run.error === "network"
        ? "Chrome’s speech recognition service could not connect. Check your connection and enable listening again."
        : "Listening stopped. Enable listening again to resume.");
      return;
    }
    this.callbacks.onStatus("restarting");
    this.restartTimer = this.schedule(() => {
      this.restartTimer = null;
      this.startRun();
    }, delay);
  }

  fail(message) {
    this.stop();
    this.callbacks.onError(message);
  }
}
