"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { API_BASE_URL } from "@/lib/api";
import {
  BargeInDetector,
  VAD,
  VadTracker,
  createAnalyserWithSink,
  pickRecorderMime,
  readRms,
  speakWithBrowserIndianVoice,
  splitIntoSpeakableChunks,
} from "@/lib/voiceLoop";

const quiet = Array<number>(8).fill(0.14);
const initial = {
  live: false,
  isRecording: false,
  isTranscribing: false,
  isSpeaking: false,
  ttsEnabled: false,
  audioLevels: quiet,
  voiceNotice: null as string | null,
};

type State = typeof initial;
type Transcript = (text: string, live: boolean) => void;

type Speech = {
  abort: AbortController;
  source: AudioBufferSourceNode | null;
  wake?: () => void;
};

// One audio session per authenticated persona. Async callbacks check ownership
// before they can start playback, reopen the mic or submit a transcript.
function createVoiceSession(
  token: string | null,
  city: string,
  update: (patch: Partial<State>) => void,
  submit: Transcript,
) {
  let live = false;
  let readAloud = false;
  let waiting = false; // a chat turn is in flight
  let starting = false;
  let speaking = false; // audio is actually audible
  let fillerPlaying = false;
  let echoGuardUntil = 0;
  let generation = 0;
  let ticks = 0;
  let context: AudioContext | null = null;
  let stream: MediaStream | null = null;
  let micOpening: Promise<boolean> | null = null;
  let micNode: MediaStreamAudioSourceNode | null = null;
  let micAnalyser: AnalyserNode | null = null;
  let outAnalyser: AnalyserNode | null = null;
  let capture: MediaRecorder | null = null;
  let speech: Speech | null = null;
  let transcription: AbortController | null = null;
  let filler: Promise<AudioBuffer | null> | null = null;
  let fillerSource: AudioBufferSourceNode | null = null;
  let fillerDone: Promise<void> = Promise.resolve();
  let fillerWake: (() => void) | undefined;
  let fillerPlayed = false;
  let preload: AbortController | null = null;
  let toolTimer: ReturnType<typeof setTimeout> | undefined;
  let resumeTimer: ReturnType<typeof setTimeout> | undefined;
  let noticeTimer: ReturnType<typeof setTimeout> | undefined;
  let meter: ReturnType<typeof setInterval> | undefined;
  const vad = new VadTracker();
  const barge = new BargeInDetector();
  const headers = { Authorization: "Bearer " + token };

  function notice(message: string) {
    clearTimeout(noticeTimer);
    update({ voiceNotice: message });
    noticeTimer = setTimeout(() => update({ voiceNotice: null }), 5000);
  }

  function audioContext() {
    context ??= new AudioContext();
    if (context.state === "suspended") void context.resume();
    return context;
  }

  // The mic stays open for the whole live call, so the noise floor is learned
  // once and barge-in can hear the user while the reply is playing.
  function openMic(): Promise<boolean> {
    if (stream?.getAudioTracks()[0]?.readyState === "live") return Promise.resolve(true);
    if (micOpening) return micOpening;
    const id = generation;
    const pending = navigator.mediaDevices
      .getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
      })
      .then((next) => {
        if (id !== generation) {
          next.getTracks().forEach((track) => track.stop());
          return false;
        }
        const ctx = audioContext();
        stream = next;
        micAnalyser = createAnalyserWithSink(ctx);
        micNode = ctx.createMediaStreamSource(next);
        micNode.connect(micAnalyser);
        startMeter();
        return true;
      })
      .finally(() => {
        if (micOpening === pending) micOpening = null;
      });
    micOpening = pending;
    return pending;
  }

  function closeMic() {
    micNode?.disconnect();
    micAnalyser?.disconnect();
    stream?.getTracks().forEach((track) => track.stop());
    micNode = micAnalyser = stream = null;
  }

  function discardMic() {
    if (capture) {
      capture.onstop = capture.onerror = capture.ondataavailable = null;
      if (capture.state !== "inactive") capture.stop();
      capture = null;
    }
    transcription?.abort();
    transcription = null;
    if (!live) closeMic();
    update({ isRecording: false, isTranscribing: false });
  }

  function startMeter() {
    meter ??= setInterval(tick, 33);
  }

  function stopMeter() {
    clearInterval(meter);
    meter = undefined;
    update({ audioLevels: quiet });
  }

  function tick() {
    const now = performance.now();
    const shown = speaking || fillerPlaying ? outAnalyser : capture ? micAnalyser : null;
    if (++ticks % 2 === 0) {
      let levels = quiet;
      if (shown) {
        const bins = new Uint8Array(shown.frequencyBinCount);
        shown.getByteFrequencyData(bins);
        levels = quiet.map((min, i) => Math.max(min, bins[2 + i * 3] / 255));
      }
      update({ audioLevels: levels });
    }
    if (micAnalyser) {
      const rms = readRms(micAnalyser);
      if (speaking) {
        if (live && barge.update(rms, now)) {
          echoGuardUntil = 0;
          stopSpeech(false);
          void startRecording(true);
        }
      } else if (fillerPlaying) {
        // Ignore mic echo while the filler clip plays.
      } else if (capture) {
        if (live) {
          const action = vad.update(rms, now);
          if (action === "stop") stopRecording();
          else if (action === "recycle") discardMic();
        } else if (now - vad.startedAt > 60000) stopRecording();
      } else if (now >= echoGuardUntil) {
        vad.observe(rms);
      }
    }
    // Watchdog: whatever ended the last step, a live call goes back to listening.
    if (live && !waiting && !speech && !capture && !transcription && !fillerPlaying && now >= echoGuardUntil) {
      void startRecording();
    } else if (!live && !capture && !speech && !fillerPlaying && !micOpening) stopMeter();
  }

  function stopFiller() {
    clearTimeout(toolTimer);
    toolTimer = undefined;
    fillerPlaying = false;
    if (fillerSource) {
      const src = fillerSource;
      fillerSource = null;
      src.onended = null;
      try { src.stop(); } catch {}
      src.disconnect();
    }
    fillerWake?.();
    fillerWake = undefined;
    fillerDone = Promise.resolve();
  }

  function scheduleResume() {
    clearTimeout(resumeTimer);
    resumeTimer = setTimeout(() => {
      resumeTimer = undefined;
      if (live && !waiting && !speech && !capture && !transcription && !fillerPlaying) {
        void startRecording();
      }
    }, 300);
  }

  function stopSpeech(naturalEnd = false) {
    const job = speech;
    speech = null;
    speaking = false;
    if (naturalEnd) echoGuardUntil = performance.now() + 400;
    if (job) {
      job.abort.abort();
      if (job.source) {
        job.source.onended = null;
        try { job.source.stop(); } catch {}
        job.source.disconnect();
      }
      job.wake?.();
      window.speechSynthesis?.cancel();
    }
    update({ isSpeaking: false });
  }

  async function synthesize(text: string, signal: AbortSignal) {
    const response = await fetch(API_BASE_URL + "/api/voice/tts", {
      method: "POST",
      headers: { ...headers, "Content-Type": "application/json" },
      body: JSON.stringify({ text: text.slice(0, 1200) }),
      signal: AbortSignal.any([signal, AbortSignal.timeout(15000)]),
    });
    if (!response.ok) throw new Error("Speech unavailable");
    const data = await response.arrayBuffer();
    signal.throwIfAborted();
    return audioContext().decodeAudioData(data);
  }

  function beginSpeaking() {
    if (speaking) return;
    speaking = true;
    barge.begin(performance.now());
    startMeter();
    update({ isSpeaking: true });
  }

  function playChunk(job: Speech, buffer: AudioBuffer) {
    const ctx = audioContext();
    outAnalyser ??= createAnalyserWithSink(ctx);
    const source = ctx.createBufferSource();
    source.buffer = buffer;
    source.connect(ctx.destination);
    source.connect(outAnalyser);
    job.source = source;
    const maxMs = Math.max(15000, Math.ceil((buffer.duration || 0) * 1000) + 3000);
    return new Promise<void>((resolve) => {
      let settled = false;
      const done = () => {
        if (settled) return;
        settled = true;
        clearTimeout(watchdog);
        if (job.wake === done) job.wake = undefined;
        resolve();
      };
      const watchdog = setTimeout(done, maxMs);
      job.wake = done;
      source.onended = done;
      try {
        source.start();
      } catch {
        done();
      }
    });
  }

  // Sentence-sized TTS requests, fetched one ahead, so the first audio starts early.
  async function speakText(text: string, after: Promise<void> = Promise.resolve()) {
    if (!(live || readAloud) || !text.trim()) {
      if (live) scheduleResume();
      return;
    }
    clearTimeout(resumeTimer);
    resumeTimer = undefined;
    discardMic();
    stopSpeech();
    const job: Speech = { abort: new AbortController(), source: null };
    speech = job;
    update({ isSpeaking: true });
    const chunks = splitIntoSpeakableChunks(text);
    const audio: Promise<AudioBuffer>[] = [];
    const prepare = (i: number) => {
      if (i >= chunks.length || audio[i] !== undefined) return;
      audio[i] = synthesize(chunks[i], job.abort.signal);
      audio[i].catch(() => {});
    };
    let next = 0;
    let active = true;
    try {
      const fillerGate = Promise.race([
        after.catch(() => {}),
        new Promise<void>((resolve) => setTimeout(resolve, 4000)),
      ]);
      for (; next < chunks.length; next++) {
        prepare(next);
        prepare(next + 1);
        const buffer = await Promise.race([
          audio[next],
          new Promise<never>((_, reject) => setTimeout(() => reject(new Error("TTS timeout")), 15000)),
        ]);
        await fillerGate;
        if (speech !== job) { active = false; return; }
        beginSpeaking();
        await playChunk(job, buffer);
        if (speech !== job) { active = false; return; }
      }
    } catch {
      if (speech !== job) { active = false; return; }
      beginSpeaking();
      const spoken = await Promise.race([
        speakWithBrowserIndianVoice(chunks.slice(next).join(" ")),
        new Promise<boolean>((resolve) => setTimeout(() => resolve(false), 15000)),
      ]);
      if (speech !== job) { active = false; return; }
      if (!spoken) notice("Couldn’t play the voice reply.");
    } finally {
      if (active && speech === job) {
        stopSpeech(true);
        if (live) scheduleResume();
      }
    }
  }

  async function transcribe(blob: Blob) {
    const request = new AbortController();
    transcription = request;
    update({ isTranscribing: true });
    let text = "";
    let failed = false;
    try {
      const body = new FormData();
      const extension = blob.type.includes("mp4") ? "mp4" : "webm";
      body.append("audio", blob, "utterance." + extension);
      const response = await fetch(API_BASE_URL + "/api/voice/stt", {
        method: "POST", headers, body,
        signal: AbortSignal.any([request.signal, AbortSignal.timeout(30000)]),
      });
      if (!response.ok) throw new Error("Transcription unavailable");
      const data = await response.json();
      text = (data.transcript ?? data.text ?? "").trim();
    } catch {
      failed = true;
    }
    if (transcription !== request) return; // superseded or stopped
    transcription = null;
    update({ isTranscribing: false });
    if (text) submit(text, live);
    else if (failed) {
      notice("Couldn’t transcribe that. Please try again.");
      if (live) scheduleResume();
    } else if (!live) notice("No speech detected. Please try again.");
    else scheduleResume();
  }

  function stopRecording() {
    if (!capture || capture.state === "inactive") return;
    capture.stop();
    update({ isRecording: false, isTranscribing: true });
  }

  async function startRecording(bargedIn = false) {
    if (capture || transcription || waiting || starting || fillerPlaying) return;
    if (!bargedIn && live && performance.now() < echoGuardUntil) return;
    clearTimeout(resumeTimer);
    resumeTimer = undefined;
    starting = true;
    stopSpeech(false);
    const id = generation;
    try {
      audioContext();
      if (!(await openMic()) || id !== generation || capture || waiting || speech || !stream) return;
      const mime = pickRecorderMime();
      const recorder = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
      const chunks: Blob[] = [];
      recorder.ondataavailable = (event) => {
        if (event.data.size) chunks.push(event.data);
      };
      recorder.onstop = () => {
        if (capture !== recorder) return;
        capture = null;
        const blob = new Blob(chunks, { type: recorder.mimeType || "audio/webm" });
        if (!live) closeMic();
        update({ isRecording: false });
        // Live mode never uploads silence; push-to-talk trusts the button.
        if (blob.size && (!live || (vad.hasSpoken && blob.size >= VAD.MIN_BLOB_BYTES))) {
          void transcribe(blob);
        } else update({ isTranscribing: false });
      };
      recorder.onerror = () => {
        stop();
        notice("Microphone interrupted. Please try again.");
      };
      // After a barge-in the user is already talking, so skip the echo warm-up.
      vad.reset(performance.now() - (bargedIn ? VAD.WARMUP_MS : 0));
      recorder.start(250);
      capture = recorder;
      startMeter();
      update({ isRecording: true, voiceNotice: null });
    } catch {
      if (id !== generation) return;
      stop();
      notice("Microphone unavailable. Check your browser permissions.");
    } finally {
      starting = false;
    }
  }

  function stop() {
    generation++;
    live = false;
    waiting = false;
    echoGuardUntil = 0;
    fillerPlaying = false;
    micOpening = null;
    preload?.abort();
    preload = null;
    filler = null;
    clearTimeout(noticeTimer);
    clearTimeout(resumeTimer);
    resumeTimer = undefined;
    stopFiller();
    stopSpeech(false);
    discardMic();
    stopMeter();
    if (context) void context.close().catch(() => {});
    context = outAnalyser = null;
    update({ live: false, voiceNotice: null });
  }

  function toggleLive() {
    if (live) return stop();
    if (waiting) return;
    discardMic();
    stopSpeech();
    try {
      audioContext();
    } catch {
      notice("Live Voice needs Web Audio support.");
      return;
    }
    live = true;
    update({ live: true, voiceNotice: null });
    void speakText("Haanji batao, aaj " + city + " mein kya mangwayein?");
    // Ask for the mic during the greeting, so listening starts without a gap.
    openMic().catch(() => {
      stop();
      notice("Microphone unavailable. Check your browser permissions.");
    });
    if (!filler) {
      preload = new AbortController();
      filler = synthesize("Ruko, check karti hoon.", preload.signal).catch(() => null);
    }
  }

  // Spoken only, never added to the chat.
  function toolStarted(name: string) {
    if (!live || fillerPlayed || toolTimer || !["search_restaurants", "get_menu"].includes(name)) return;
    const cached = filler;
    toolTimer = setTimeout(async () => {
      const id = generation;
      const clip = await cached;
      if (!clip || id !== generation || !waiting || speech || fillerPlayed) return;
      fillerPlayed = true;
      const ctx = audioContext();
      outAnalyser ??= createAnalyserWithSink(ctx);
      const source = ctx.createBufferSource();
      source.buffer = clip;
      source.connect(ctx.destination);
      source.connect(outAnalyser);
      fillerSource = source;
      fillerPlaying = true;
      startMeter();
      fillerDone = new Promise((resolve) => {
        fillerWake = resolve;
        source.onended = () => {
          if (fillerSource === source) {
            fillerSource = null;
            fillerPlaying = false;
            echoGuardUntil = performance.now() + 400;
          }
          fillerWake = undefined;
          resolve();
        };
      });
      source.start();
    }, 400);
  }

  return {
    startRecording: () => startRecording(),
    stopRecording,
    speakText: (text: string) => speakText(text),
    toggleLive,
    stop,
    toolStarted,
    toolEnded() {}, // The filler covers the whole turn, not one fast tool call.
    toggleRecording: () => (capture ? stopRecording() : void startRecording()),
    clearVoiceNotice: () => update({ voiceNotice: null }),
    toggleTts() {
      readAloud = !readAloud;
      if (readAloud) audioContext();
      else if (!live) stopSpeech();
      update({ ttsEnabled: readAloud });
    },
    interrupt() {
      stopFiller();
      stopSpeech();
      waiting = false;
      if (live) void startRecording();
    },
    beginTurn() {
      waiting = true;
      fillerPlayed = false;
      clearTimeout(resumeTimer);
      resumeTimer = undefined;
      stopFiller();
      discardMic();
      stopSpeech();
      return live;
    },
    finishTurn(text: string) {
      try {
        waiting = false;
        clearTimeout(toolTimer);
        toolTimer = undefined;
        if ((live || readAloud) && text.trim()) {
          void speakText(text, fillerDone);
        } else {
          stopFiller();
          if (live) scheduleResume();
        }
      } catch {
        stopFiller();
        if (live) scheduleResume();
      }
    },
    dispose() {
      stop();
      preload?.abort();
      filler = null;
      readAloud = false;
      update(initial);
    },
  };
}

export function useVoice(token: string | null, city: string, onTranscript: Transcript) {
  const [state, setState] = useState(initial);
  const callback = useRef(onTranscript);
  useEffect(() => { callback.current = onTranscript; }, [onTranscript]);
  const session = useMemo(() => createVoiceSession(
    token, city, (patch) => setState((prev) => ({ ...prev, ...patch })),
    (text, live) => callback.current(text, live),
  ), [token, city]);
  useEffect(() => () => session.dispose(), [session]);
  return { ...state, ...session };
}

export type UseVoiceResult = ReturnType<typeof useVoice>;

