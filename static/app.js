import { SpeechInput } from "./speech.mjs";
import { State, VoiceSession } from "./voice-session.mjs";

const form = document.querySelector("#capture-form");
const transcriptField = document.querySelector("#transcript");
const saveButton = document.querySelector("#save");
const statusLine = document.querySelector("#status");
const notesList = document.querySelector("#notes");
const sessionsList = document.querySelector("#sessions");
const unfinishedSection = document.querySelector("#unfinished");
const initialData = JSON.parse(document.querySelector("#initial-data").textContent);
const dateFormat = new Intl.DateTimeFormat(undefined, { dateStyle: "medium" });
const listenButton = document.querySelector("#listen");
const startButton = document.querySelector("#start-capture");
const stopButton = document.querySelector("#stop-capture");
const discardButton = document.querySelector("#discard-draft");
const voiceStatus = document.querySelector("#voice-status");
const liveTranscript = document.querySelector("#live-transcript");
const finalSpeech = document.querySelector("#final-speech");
const interimSpeech = document.querySelector("#interim-speech");

let busy = false;
let pendingSubmission = null;
let voiceDraft = null;
let microphone = "off";

const voice = new VoiceSession({
  canStart: () => microphone === "active" && !busy && !pendingSubmission && !transcriptField.value.trim(),
  createId: () => crypto.randomUUID(),
  onChange: renderCapture,
  onComplete: (capture) => {
    keepVoiceDraft(capture);
    void submitDraft();
  },
  onDraft: keepVoiceDraft,
});
const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
const speech = window.isSecureContext && typeof Recognition === "function"
  ? new SpeechInput(Recognition, {
    onFinal: (text) => voice.receiveFinal(text),
    onInterim: (text) => voice.receiveInterim(text),
    onStatus: (status) => {
      microphone = status;
      renderCapture();
    },
    onError: (message) => voice.disable(message),
  })
  : null;

function keepVoiceDraft(capture) {
  voiceDraft = capture;
  transcriptField.value = capture.transcript;
}

function voiceMessage() {
  if (!speech) return "Speech recognition is unavailable here. Use the text draft or open Tortuga in desktop Chrome on localhost.";
  if (voice.state === State.FINALIZING) return "Finishing your voice transcript…";
  if (voice.state === State.RECORDING) {
    return microphone === "active" ? "Recording. Say “Close Tortuga” or choose Stop and save."
      : "Recording paused while the microphone reconnects.";
  }
  if (voice.message) {
    return voiceDraft && !voice.enabled
      ? voice.message + " Your draft is available below."
      : voice.message;
  }
  if (!voice.enabled) {
    return voiceDraft ? "Listening is disabled. Save or discard your voice draft below." : "Listening is disabled.";
  }
  if (busy) return "Listening is paused while Tortuga saves your notes.";
  if (microphone !== "active") {
    return microphone === "restarting" ? "Reconnecting to speech recognition…" : "Connecting to the microphone…";
  }
  if (transcriptField.value.trim()) return "Listening. Save or clear the text draft before starting a voice note.";
  return "Listening for “Hey Tortuga”. You can also choose Start.";
}

function renderCapture() {
  const capturing = voice.state === State.RECORDING || voice.state === State.FINALIZING;
  const locked = busy || capturing;
  listenButton.textContent = voice.enabled ? "Disable listening" : "Enable listening";
  listenButton.disabled = !speech || (!voice.enabled && (busy || pendingSubmission !== null));
  startButton.disabled = voice.state !== State.IDLE || !voice.canStart();
  stopButton.disabled = voice.state !== State.RECORDING;
  saveButton.disabled = locked;
  saveButton.textContent = pendingSubmission ? "Try saving again" : "Save and organize";
  transcriptField.readOnly = locked || pendingSubmission !== null;
  discardButton.hidden = !voiceDraft || pendingSubmission !== null;
  discardButton.disabled = locked;
  for (const button of sessionsList.querySelectorAll("button")) button.disabled = locked;
  const message = voiceMessage();
  if (voiceStatus.textContent !== message) voiceStatus.textContent = message;
  liveTranscript.hidden = !capturing;
  finalSpeech.textContent = voice.capture?.transcript ?? "";
  interimSpeech.textContent = voice.interim;
}

function element(tag, text, className) {
  const node = document.createElement(tag);
  node.textContent = text;
  if (className) node.className = className;
  return node;
}

function renderNotes(notes) {
  notesList.replaceChildren();
  if (notes.length === 0) {
    notesList.append(element("p", "Your organized notes will appear here.", "muted"));
  }
  for (const note of notes) {
    const card = element("article", "", "card");
    const date = element("time", dateFormat.format(new Date(note.created_at)));
    date.dateTime = note.created_at;
    const metadata = element("div", "", "metadata");
    metadata.append(element("span", note.category, "category"), date);
    card.append(metadata, element("h3", note.title), element("p", note.description, "note-text"));
    if (note.latex) card.append(element("code", note.latex));
    if (note.tags.length) card.append(element("p", note.tags.join(" · "), "muted"));
    notesList.append(card);
  }
}

function renderSession(session) {
  const previous = document.getElementById(`session-${session.id}`);
  if (session.status === "completed") {
    previous?.remove();
  } else {
    const card = element("article", "", "card");
    card.id = `session-${session.id}`;
    const message = session.status === "processing"
      ? "Organization is in progress. If it was interrupted, you can retry after five minutes."
      : session.error_message ?? "This transcript is ready to organize.";
    const details = document.createElement("details");
    details.append(
      element("summary", "View saved transcript"),
      element("p", session.transcript, "note-text"),
    );
    const retry = element("button", "Retry organization", "secondary");
    retry.type = "button";
    retry.disabled = saveButton.disabled;
    retry.addEventListener("click", () => retrySession(session.id));
    card.append(element("p", message), details, retry);
    if (previous) previous.replaceWith(card);
    else sessionsList.prepend(card);
  }
  unfinishedSection.hidden = sessionsList.childElementCount === 0;
}

async function requestJson(path, body) {
  const options = body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  };
  const response = await fetch(path, options);
  return { response, data: await response.json() };
}

function beginProcessing() {
  if (busy || !voice.beginProcessing()) return false;
  busy = true;
  speech?.stop();
  renderCapture();
  return true;
}

function finishProcessing() {
  busy = false;
  voice.finishProcessing(pendingSubmission && voice.enabled
    ? "Confirm the draft save below to resume voice capture."
    : "");
  if (voice.enabled && !pendingSubmission) speech?.start();
}

async function showResult(session) {
  renderSession(session);
  if (session.status === "completed") {
    try {
      const { response, data } = await requestJson("/api/notes");
      if (!response.ok) throw new Error("Could not load notes");
      renderNotes(data.notes);
    } catch {
      statusLine.textContent = "Transcript saved. Reload the page to see the updated notes.";
      return;
    }
    statusLine.textContent = "Transcript saved and organized.";
  } else if (session.status === "failed") {
    statusLine.textContent = "Transcript saved. See the organization issue below.";
  } else {
    statusLine.textContent = "Transcript saved. Organization is still in progress.";
  }
}

async function submitDraft() {
  if (busy) return;
  const transcript = transcriptField.value;
  const limit = Number(transcriptField.dataset.limit);
  if (!transcript.trim() || [...transcript].length > limit) {
    statusLine.textContent = `Enter a transcript of up to ${limit.toLocaleString()} characters.`;
    voice.finishProcessing();
    return;
  }
  if (!beginProcessing()) return;
  pendingSubmission ??= {
    id: voiceDraft?.id ?? crypto.randomUUID(),
    transcript,
    timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
    ...(voiceDraft && { started_at: voiceDraft.started_at, ended_at: voiceDraft.ended_at }),
  };
  statusLine.textContent = "Saving and organizing your transcript…";
  try {
    const { response, data } = await requestJson("/api/sessions", pendingSubmission);
    if (data.session) {
      pendingSubmission = null;
      voiceDraft = null;
      transcriptField.value = "";
      await showResult(data.session);
    } else if ([400, 403, 409, 413, 415].includes(response.status)) {
      pendingSubmission = null;
      if (response.status === 409 && voiceDraft) voiceDraft.id = crypto.randomUUID();
      statusLine.textContent = data.error;
    } else {
      throw new Error("Save could not be confirmed");
    }
  } catch {
    statusLine.textContent = "Could not confirm the save. Your draft is still here. Try saving again.";
  } finally {
    finishProcessing();
  }
}

async function retrySession(id) {
  if (!beginProcessing()) return;
  statusLine.textContent = "Organizing your saved transcript…";
  try {
    const { data } = await requestJson(`/api/sessions/${id}/retry`, {});
    if (data.session) await showResult(data.session);
    else statusLine.textContent = data.error;
  } catch {
    statusLine.textContent = "Could not check the retry. Your saved transcript remains available.";
  } finally {
    finishProcessing();
  }
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  void submitDraft();
});
transcriptField.addEventListener("input", renderCapture);
listenButton.addEventListener("click", () => {
  if (voice.enabled) {
    speech.stop();
    voice.disable();
  } else if (voice.enable()) {
    speech.start();
  }
});
startButton.addEventListener("click", () => {
  if (!voice.start()) return;
  // Drop any idle audio the browser had not finalized when Start was clicked.
  speech.stop();
  speech.start();
});
stopButton.addEventListener("click", () => {
  if (voice.beginStop()) speech.flush(() => voice.finish());
});
discardButton.addEventListener("click", () => {
  if (!voiceDraft || pendingSubmission || busy) return;
  voiceDraft = null;
  transcriptField.value = "";
  statusLine.textContent = "Voice draft discarded.";
  renderCapture();
});
window.addEventListener("pagehide", () => {
  speech?.stop();
  voice.disable();
});

renderNotes(initialData.notes);
for (const session of initialData.sessions.reverse()) renderSession(session);
renderCapture();
