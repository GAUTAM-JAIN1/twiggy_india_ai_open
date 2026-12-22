"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { API_BASE_URL } from "@/lib/api";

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
  let waiting = false;
  let generation = 0;
  let context: AudioContext | null = null;
  let capture: MediaRecorder | null = null;
  let playback: AudioBufferSourceNode | null = null;
  let speechRequest: AbortController | null = null;
  let transcription: AbortController | null = null;
  let filler: Promise<AudioBuffer | null> | null = null;
  let preload: AbortController | null = null;
  let fillerPlayed = false;
  let toolTimer: ReturnType<typeof setTimeout> | undefined;
  let noticeTimer: ReturnType<typeof setTimeout> | undefined;
  let meter: ReturnType<typeof setInterval> | undefined;
  let recordingLimit: ReturnType<typeof setTimeout> | undefined;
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

  function stopMeter() {
    clearInterval(meter);
    clearTimeout(recordingLimit);
    update({ audioLevels: quiet });
  }

  function monitor(node: AudioNode, detectSilence: boolean) {
    stopMeter();
    const analyser = node.context.createAnalyser();
    analyser.fftSize = 1024;
    node.connect(analyser);
    const samples = new Float32Array(analyser.fftSize);
    const levels = new Uint8Array(analyser.frequencyBinCount);
    let speechFrames = 0;
    let lastSpeech = 0;
    meter = setInterval(() => {
      analyser.getByteFrequencyData(levels);
      update({
        audioLevels: quiet.map((min, i) => Math.max(min, levels[2 + i * 3] / 255)),
      });
      if (!detectSilence) return;
      analyser.getFloatTimeDomainData(samples);
      let sum = 0;
      for (const sample of samples) sum += sample * sample;
      const rms = Math.sqrt(sum / samples.length);
      const now = performance.now();
      if (rms >= 0.018) {
        if (++speechFrames >= 2) lastSpeech = now;
      } else {
        speechFrames = 0;
        if (lastSpeech && now - lastSpeech >= 1300) stopRecording();
      }
    }, 50);
  }

  function cancelSpeech() {
    speechRequest?.abort();
    speechRequest = null;
    if (playback) {
      playback.onended = null;
      playback.stop();
      playback.disconnect();
      playback = null;
      stopMeter();
    }
    update({ isSpeaking: false });
  }

  function discardMic() {
    clearTimeout(recordingLimit);
    if (capture) {
      capture.onstop = null;
      capture.ondataavailable = null;
      if (capture.state !== "inactive") capture.stop();
      capture.stream.getTracks().forEach((track) => track.stop());
      capture = null;
      stopMeter();
    }
    transcription?.abort();
    transcription = null;
    update({ isRecording: false, isTranscribing: false });
  }

  async function synthesize(text: string, signal: AbortSignal) {
    const response = await fetch(API_BASE_URL + "/api/voice/tts", {
      method: "POST",
      headers: { ...headers, "Content-Type": "application/json" },
      body: JSON.stringify({ text: text.slice(0, 1200) }),
      signal,
    });
    if (!response.ok) throw new Error("Speech unavailable");
    const data = await response.arrayBuffer();
    signal.throwIfAborted();
    return audioContext().decodeAudioData(data);
  }

  function resumeListening() {
    if (live && !waiting && !capture && !transcription && !speechRequest) {
      void startRecording();
    }
  }

  function play(buffer: AudioBuffer) {
    const ctx = audioContext();
    const source = ctx.createBufferSource();
    playback = source;
    source.buffer = buffer;
    source.connect(ctx.destination);
    monitor(source, false);
    source.onended = () => {
      if (playback !== source) return;
      playback = null;
      source.disconnect();
      stopMeter();
      update({ isSpeaking: false });
      resumeListening();
    };
    update({ isSpeaking: true });
    source.start();
  }

  async function speakText(text: string) {
    if (!(live || readAloud) || !text.trim()) return resumeListening();
    discardMic();
    cancelSpeech();
    const request = new AbortController();
    speechRequest = request;
    update({ isSpeaking: true });
    try {
      const audio = await synthesize(text, request.signal);
      if (request.signal.aborted) return;
      speechRequest = null;
      play(audio);
    } catch {
      if (request.signal.aborted) return;
      cancelSpeech();
      notice("Couldn’t play the voice reply.");
      resumeListening();
    }
  }

  async function transcribe(blob: Blob, id: number) {
    if (!blob.size) return resumeListening();
    const request = new AbortController();
    transcription = request;
    update({ isTranscribing: true });
    try {
      const body = new FormData();
      body.append("audio", blob, "utterance.webm");
      const response = await fetch(API_BASE_URL + "/api/voice/stt", {
        method: "POST", headers, body, signal: request.signal,
      });
      if (!response.ok) throw new Error("Transcription unavailable");
      const data = await response.json();
      if (generation !== id) return;
      const text = (data.transcript ?? data.text ?? "").trim();
      if (text) {
        transcription = null;
        update({ isTranscribing: false });
        submit(text, live);
        return;
      }
      notice("No speech detected. Please try again.");
    } catch {
      if (generation !== id) return;
      notice("Couldn’t transcribe that. Please try again.");
    }
    if (generation === id) {
      transcription = null;
      update({ isTranscribing: false });
      resumeListening();
    }
  }

  function stopRecording() {
    if (!capture || capture.state === "inactive") return;
    stopMeter();
    capture.stop();
    capture.stream.getTracks().forEach((track) => track.stop());
    update({ isRecording: false, isTranscribing: true });
  }

  async function startRecording() {
    if (capture || transcription || waiting) return;
    cancelSpeech();
    const id = ++generation;
    let stream: MediaStream | undefined;
    try {
      const ctx = audioContext();
      stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true },
      });
      if (id !== generation) {
        stream.getTracks().forEach((track) => track.stop());
        return;
      }
      const recorder = new MediaRecorder(stream);
      capture = recorder;
      const chunks: Blob[] = [];
      recorder.ondataavailable = (event) => {
        if (event.data.size) chunks.push(event.data);
      };
      recorder.onstop = () => {
        if (id !== generation) return;
        capture = null;
        stopMeter();
        recorder.stream.getTracks().forEach((track) => track.stop());
        update({ isRecording: false, isTranscribing: false });
        void transcribe(new Blob(chunks, { type: recorder.mimeType || "audio/webm" }), id);
      };
      recorder.onerror = () => {
        if (id !== generation) return;
        stop();
        notice("Microphone interrupted. Please try again.");
      };
      monitor(ctx.createMediaStreamSource(stream), live);
      recorder.start();
      recordingLimit = setTimeout(stopRecording, 60000);
      update({ isRecording: true, voiceNotice: null });
    } catch {
      stream?.getTracks().forEach((track) => track.stop());
      if (id !== generation) return;
      stop();
      notice("Microphone unavailable. Check your browser permissions.");
    }
  }

  function stop() {
    generation++;
    live = false;
    waiting = false;
    clearTimeout(toolTimer);
    clearTimeout(noticeTimer);
    cancelSpeech();
    discardMic();
    stopMeter();
    if (context) void context.close().catch(() => {});
    context = null;
    update({ live: false, voiceNotice: null });
  }

  function toggleLive() {
    if (live) return stop();
    if (waiting) return;
    generation++;
    discardMic();
    cancelSpeech();
    try {
      audioContext();
    } catch {
      notice("Live Voice needs Web Audio support.");
      return;
    }
    live = true;
    update({ live: true, voiceNotice: null });
    void speakText("Haanji batao, " + city + " mein aaj kya order karein?");
    if (!filler) {
      preload = new AbortController();
      filler = synthesize("Ek second, menu dekh rahi hoon.", preload.signal).catch(() => null);
    }
  }

  function toolStarted(name: string) {
    if (!live || fillerPlayed || !["search_restaurants", "get_menu"].includes(name)) return;
    clearTimeout(toolTimer);
    const cached = filler;
    toolTimer = setTimeout(async () => {
      const clip = await cached;
      if (!clip || !live || !waiting || !toolTimer || playback || fillerPlayed) return;
      fillerPlayed = true;
      play(clip);
    }, 450);
  }

  function toolEnded() {
    clearTimeout(toolTimer);
    toolTimer = undefined;
  }

  return {
    startRecording, stopRecording, speakText, toggleLive, stop,
    toolStarted, toolEnded,
    toggleRecording: () => capture ? stopRecording() : void startRecording(),
    clearVoiceNotice: () => update({ voiceNotice: null }),
    toggleTts() {
      readAloud = !readAloud;
      if (readAloud) audioContext();
      else if (!live) cancelSpeech();
      update({ ttsEnabled: readAloud });
    },
    interrupt() {
      toolEnded();
      cancelSpeech();
      waiting = false;
      resumeListening();
    },
    beginTurn() {
      generation++;
      waiting = true;
      fillerPlayed = false;
      discardMic();
      cancelSpeech();
      return live;
    },
    finishTurn(text: string) {
      waiting = false;
      toolEnded();
      cancelSpeech();
      void speakText(text);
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

