export const State = Object.freeze({
  DISABLED: "DISABLED",
  IDLE: "IDLE",
  RECORDING: "RECORDING",
  FINALIZING: "FINALIZING",
  PROCESSING: "PROCESSING",
  ERROR: "ERROR",
});

const WAKE = /^[\s\p{P}]*hey[\s\p{P}]+tortuga(?![\p{L}\p{N}\p{M}_]|['’]\p{L})/iu;
const CLOSE = /(?<![\p{L}\p{N}\p{M}_])close[\s\p{P}]+tortuga[\s\p{P}]*$/iu;

function afterWake(text) {
  const match = WAKE.exec(text);
  if (!match) return null;
  let remainder = text.slice(match[0].length);
  if (/^["“”‘’]/u.test(text.trimStart())) remainder = remainder.replace(/^[,.:;!?…]*["”’]/u, "");
  return remainder.replace(/^[\s,.:;!?…]+/u, "").replace(/^[-–—]\s+/u, "");
}

function beforeClose(text) {
  if (!CLOSE.test(text)) return null;
  while (CLOSE.test(text)) {
    text = text.replace(CLOSE, "").replace(/(?:^|\s)["“‘]$/u, "")
      .replace(/[\s,;:]+$/u, "").replace(/\s+[-–—]$/u, "");
  }
  return text;
}

function appendSpeech(transcript, text) {
  if (!transcript || /\s$/u.test(transcript) || /^[\s.,;:?!%)}\]]/u.test(text)) {
    return transcript + text;
  }
  return transcript + " " + text;
}

export class VoiceSession {
  constructor({ canStart, createId, onChange, onComplete, onDraft }) {
    this.canStart = canStart;
    this.createId = createId;
    this.onChange = onChange;
    this.onComplete = onComplete;
    this.onDraft = onDraft;
    this.state = State.DISABLED;
    this.enabled = false;
    this.capture = null;
    this.interim = "";
    this.message = "";
  }

  enable() {
    if (this.enabled || this.state === State.PROCESSING) return false;
    this.enabled = true;
    this.state = State.IDLE;
    this.message = "";
    this.onChange();
    return true;
  }

  disable(message = "") {
    this.enabled = false;
    this.message = message;
    const draft = this.takeCapture();
    if (this.state !== State.PROCESSING) this.state = message ? State.ERROR : State.DISABLED;
    if (draft?.transcript) this.onDraft(draft);
    this.onChange();
  }

  start() {
    if (this.state !== State.IDLE || !this.canStart()) return false;
    this.capture = {
      id: this.createId(),
      transcript: "",
      started_at: new Date().toISOString(),
    };
    this.state = State.RECORDING;
    this.message = "";
    this.onChange();
    return true;
  }

  receiveFinal(text) {
    if (this.state === State.IDLE) {
      if (afterWake(text) === null || !this.start()) return;
      // A repeated wake phrase at the start of this result still starts only one capture.
      let remainder;
      while ((remainder = afterWake(text)) !== null) text = remainder;
    }
    if (this.state !== State.RECORDING && this.state !== State.FINALIZING) return;
    const remainingText = beforeClose(text);
    const content = remainingText ?? text;
    if (content.trim() && afterWake(content) !== "") {
      this.capture.transcript = appendSpeech(this.capture.transcript, content);
    }
    this.interim = "";
    if (remainingText !== null) {
      this.beginStop();
      this.finish();
    } else {
      this.onChange();
    }
  }

  receiveInterim(text) {
    if (this.state !== State.RECORDING && this.state !== State.FINALIZING) return;
    if (this.interim === text) return;
    this.interim = text;
    this.onChange();
  }

  beginStop() {
    if (this.state !== State.RECORDING) return false;
    this.state = State.FINALIZING;
    this.onChange();
    return true;
  }

  finish() {
    if (this.state !== State.FINALIZING) return;
    const capture = this.takeCapture();
    if (capture.transcript) {
      this.state = State.PROCESSING;
      this.onComplete(capture);
    } else {
      this.state = State.IDLE;
      this.message = "No speech was captured. Ready for another note.";
    }
    this.onChange();
  }

  beginProcessing() {
    if (this.state === State.RECORDING || this.state === State.FINALIZING) return false;
    this.state = State.PROCESSING;
    this.message = "";
    this.onChange();
    return true;
  }

  finishProcessing(message = "") {
    if (this.state !== State.PROCESSING) return;
    this.state = message ? State.ERROR : this.enabled ? State.IDLE : State.DISABLED;
    this.message = message;
    this.onChange();
  }

  takeCapture() {
    const capture = this.capture;
    this.capture = null;
    this.interim = "";
    if (!capture) return null;
    return {
      ...capture,
      transcript: capture.transcript.trim(),
      ended_at: new Date().toISOString(),
    };
  }
}
