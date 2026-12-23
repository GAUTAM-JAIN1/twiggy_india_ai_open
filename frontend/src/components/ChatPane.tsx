"use client";
import dynamic from "next/dynamic";
import {
  ArrowUp,
  Mic,
  AudioLines,
  ShieldAlert,
  Square,
  Volume2,
  VolumeX,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { ChatMessage, UserProfile } from "@/lib/types";
import type { UseVoiceResult } from "@/hooks/useVoice";
import { ToolCallTrace } from "./ToolCallTrace";
import { OrderConfirmationCard } from "./OrderConfirmationCard";
import { SceneBoundary } from "./SceneBoundary";

const Orb = dynamic(() => import("./VoiceOrb3D"), { ssr: false });

// Treat every fragment as React text, including HTML-looking model output.
function inline(text: string) {
  return text.split(/(\*{3}[^*\n]+\*{3}|\*{2}[^*\n]+\*{2}|\*[^*\n]+\*)/g)
    .map((part, i) => {
      const content = part.replace(/\*|`|__/g, "").replace(/\s*\|\s*/g, " · ");
      if (i % 2 === 0) return content;
      if (part.startsWith("***")) return <strong key={i}><em>{content}</em></strong>;
      if (part.startsWith("**")) return <strong key={i}>{content}</strong>;
      return <em key={i}>{content}</em>;
    });
}

const bullet = /^\s*[-*•]\s+/;
const tableRow = /^\s*\|/;
const tableRule = /^[\s|:-]*-{2}[\s|:-]*$/;

function cells(line: string) {
  return line.trim().replace(/^\||\|$/g, "").split("|").map((cell) => cell.trim());
}

function ChatText({ text }: { text: string }) {
  const lines = text.split(/\r?\n/);
  const blocks = [];
  for (let i = 0; i < lines.length; ) {
    const start = i;
    if (tableRow.test(lines[i])) {
      const rows = [];
      while (i < lines.length && tableRow.test(lines[i])) rows.push(lines[i++]);
      const headed = rows.length > 1 && tableRule.test(rows[1]);
      blocks.push(
        <div className="overflow-x-auto" key={start}>
          <table className="text-left">
            <tbody>
              {rows.filter((row) => !tableRule.test(row)).map((row, r) => (
                <tr key={r}>
                  {cells(row).map((cell, c) =>
                    headed && r === 0
                      ? <th className="pr-3 align-top" key={c}>{inline(cell)}</th>
                      : <td className="pr-3 align-top" key={c}>{inline(cell)}</td>,
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>,
      );
    } else if (bullet.test(lines[i])) {
      const items = [];
      while (i < lines.length && bullet.test(lines[i])) {
        items.push(<li key={i}>{inline(lines[i].replace(bullet, ""))}</li>);
        i++;
      }
      blocks.push(<ul className="list-disc pl-5" key={start}>{items}</ul>);
    } else {
      const line = lines[i++];
      const heading = /^\s*#{1,6}\s+/;
      if (heading.test(line)) {
        blocks.push(<div key={start}><strong>{inline(line.replace(heading, ""))}</strong></div>);
      } else blocks.push(<div key={start}>{line ? inline(line) : <br />}</div>);
    }
  }
  return <>{blocks}</>;
}
interface Props {
  user: UserProfile;
  messages: ChatMessage[];
  sending: boolean;
  voice: UseVoiceResult;
  onSendMessage: (text: string) => void;
  onConfirmPreview: (id: string) => void;
  onPeanut: () => void;
  onStopStream: () => void;
  onEdit: () => void;
  cartHash: string | null;
}

function refusal(message: ChatMessage) {
  const trace = message.toolTraces?.find(
    (t) => t.status === "GUARDRAIL_BLOCKED",
  );
  const result = trace?.result as { error?: { message?: string } } | undefined;
  if (trace)
    return result?.error?.message || message.content || trace.error_code;
  // Some menu conflicts are refused before an add_to_cart call.
  if (
    message.role === "assistant" &&
    /(^Blocked (because|by|due to)|which you listed as an allergen|classification conflicts with your|exceeds your ₹.+budget before fees| is currently closed\.)/i.test(
      message.content,
    )
  )
    return message.content;
}
export function ChatPane({
  user,
  messages,
  sending,
  voice,
  onSendMessage,
  onStopStream,
  onPeanut,
  onConfirmPreview,
  onEdit,
  cartHash,
}: Props) {
  const [draft, setDraft] = useState("");
  const scroll = useRef<HTMLDivElement>(null);
  const follow = useRef(true);
  const idle = !messages.length;
  const last = messages.at(-1);
  const [pulse, setPulse] = useState<"blocked" | "verified" | null>(null);
  const flash =
    last && refusal(last)
      ? "blocked"
      : last?.preview ||
          last?.toolTraces?.some(
            (t) => t.name === "place_order" && t.status === "OK",
          )
        ? "verified"
        : null;
  useEffect(() => {
    if (!flash) return;
    setPulse(flash);
    const id = setTimeout(() => setPulse(null), 2800);
    return () => {
      clearTimeout(id);
      setPulse(null);
    };
  }, [flash, last?.id]);
  useEffect(() => {
    const el = scroll.current;
    if (
      el &&
      (follow.current ||
        (messages.at(-2)?.role === "user" && last?.streaming && !last.content))
    )
      el.scrollTop = el.scrollHeight;
  }, [messages, last]);
  const audio = voice.isRecording || voice.isSpeaking;
  const mode =
    audio ? "voice" : pulse || (sending || voice.isTranscribing ? "thinking" : "idle");
  const interrupt = () => {
    if (sending) onStopStream();
    voice.interrupt();
  };
  const suggestions = [
    ["🌶️", "Spicy veg under ₹300", "Order something spicy and veg under ₹300"],
    ["🥗", "Light Jain lunch", "Order a light Jain lunch"],
    ["🍛", "Biryani for two", "Order biryani for two"],
    ["🛡️", "Try a peanut check", ""],
  ];
  function send(text: string) {
    if (!text.trim() || sending) return;
    follow.current = true;
    onSendMessage(text);
    setDraft("");
  }
  return (
    <div className={"chat " + (idle ? "idle" : "docked")}>
      <div className="orb" data-mode={mode}>
        <SceneBoundary fallback={<span className="orbFallback" />}>
          <Orb state={mode} volume={Math.max(...voice.audioLevels)} />
        </SceneBoundary>
        <button
          type="button"
          className="orbToggle"
          aria-label={voice.live && voice.isSpeaking ? "Interrupt and listen" : "Toggle Live Voice"}
          aria-pressed={voice.live}
          disabled={!voice.live && (sending || voice.isTranscribing)}
          onClick={voice.live && voice.isSpeaking ? interrupt : voice.toggleLive}
        />
      </div>
      {idle ? (
        <section className="welcome">
          <h1>
            Hungry in <em>{user.city}?</em>
          </h1>
          <div className="cravings">
            {suggestions.map(([emoji, label, prompt]) => (
              <button
                key={label}
                disabled={sending}
                onClick={() => (prompt ? send(prompt) : onPeanut())}
              >
                <span>{emoji}</span>
                {label}
              </button>
            ))}
          </div>
        </section>
      ) : (
        <div
          className="thread"
          ref={scroll}
          role="log"
          onScroll={(e) => {
            const n = e.currentTarget;
            follow.current = n.scrollTop + n.clientHeight > n.scrollHeight - 60;
          }}
        >
          {messages.map((m) => {
            const blocked = refusal(m);
            const filtered = m.toolTraces?.some((t) => {
              if (t.name !== "get_menu") return false;
              const data = (
                t.result as {
                  data?: {
                    restaurant?: { untrusted_description_flag: boolean };
                    dishes?: { untrusted_description_flag: boolean }[];
                  };
                }
              )?.data;
              return (
                data?.restaurant?.untrusted_description_flag ||
                data?.dishes?.some((d) => d.untrusted_description_flag)
              );
            });
            return (
              <div key={m.id} className={"message " + m.role}>
                {!!m.toolTraces?.length && (
                  <ToolCallTrace traces={m.toolTraces} />
                )}
                {filtered && (
                  <div className="alert">
                    <ShieldAlert />
                    Unsafe menu text ignored
                  </div>
                )}
                {blocked && (
                  <div className="alert" role="alert">
                    <ShieldAlert />
                    <div>
                      <strong>Guardrail blocked</strong>
                      <ChatText text={m.content.trim() || blocked} />
                    </div>
                  </div>
                )}
                {m.content && !blocked && (
                  <div className="bubble"><ChatText text={m.content} /></div>
                )}
                {m.error && <div className="alert"><ChatText text={m.error} /></div>}
                {m.streaming && !m.content && !m.preview && (
                  <span className="thinking">Thinking…</span>
                )}
                {m.preview && (
                  <OrderConfirmationCard
                    preview={m.preview}
                    submitting={sending}
                    state={
                      m.previewState === "pending" &&
                      cartHash !== m.preview.cart_hash
                        ? "stale"
                        : m.previewState
                    }
                    onEdit={onEdit}
                    onConfirm={(id) => {
                      follow.current = true;
                      onConfirmPreview(id);
                    }}
                  />
                )}
              </div>
            );
          })}
        </div>
      )}
      <div className="composer">
        <div className="voiceControls">
          <button
            type="button"
            aria-pressed={voice.live}
            disabled={!voice.live && (sending || voice.isRecording || voice.isTranscribing)}
            onClick={voice.toggleLive}
          >
            <AudioLines /> Live Voice
          </button>
          {voice.live && voice.isSpeaking && (
            <button type="button" onClick={interrupt}>Interrupt</button>
          )}
        </div>
        {voice.voiceNotice && (
          <button className="notice" onClick={voice.clearVoiceNotice}>
            {voice.voiceNotice}
          </button>
        )}
        <form
          onSubmit={(e) => {
            e.preventDefault();
            send(draft);
          }}
        >
          {!voice.live && <button
            type="button"
            aria-label={
              voice.ttsEnabled ? "Mute replies" : "Read replies aloud"
            }
            aria-pressed={voice.ttsEnabled}
            onClick={voice.toggleTts}
            className="sound"
          >
            {voice.ttsEnabled ? <Volume2 /> : <VolumeX />}
          </button>}
          {voice.isRecording || voice.isTranscribing ? (
            <span>{voice.isRecording ? "Listening…" : "Transcribing…"}</span>
          ) : (
            <input
              placeholder="Type or speak your order..."
              aria-label="Message Genie"
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
            />
          )}
          {audio && (
            <div className="wave">
              {voice.audioLevels.map((v, i) => (
                <i key={i} style={{ height: v * 28 + "px" }} />
              ))}
            </div>
          )}
          {!voice.live && <button
            type="button"
            className="mic"
            aria-label={
              voice.isRecording ? "Stop recording" : "Start recording"
            }
            disabled={voice.isTranscribing || sending}
            onClick={() => void voice.toggleRecording()}
          >
            {voice.isRecording ? <Square /> : <Mic />}
          </button>}
          {sending ? (
            <button
              type="button"
              className="send"
              aria-label="Stop reply"
              onClick={onStopStream}
            >
              <Square />
            </button>
          ) : (
            <button
              type="submit"
              disabled={
                !draft.trim() || voice.isRecording || voice.isTranscribing
              }
              className="send"
              aria-label="Send message"
            >
              <ArrowUp />
            </button>
          )}
        </form>
      </div>
    </div>
  );
}
