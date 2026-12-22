import { toaster } from "@decky/api";
import { useEffect, useState } from "react";
import { Phase, State } from "./backend";

export const PHASES: Record<Phase, string> = {
  idle: "Ready",
  recording: "Listening",
  transcribing: "Writing down what you said",
  thinking: "Working on it",
  speaking: "Speaking",
};

const LINGER_MS = 400; // Bridges the short idle moment when one turn interrupts another.
const LIMIT_MS = 30 * 60 * 1000; // In case the backend dies and never reports that it finished.
const MISC_TOAST = 31;
const NEW = 0;

let last: State | null = null; // The latest state.
let state: State | null = null; // The latest one worth showing; it stays up while the notification slides away.
const listeners = new Set<() => void>();
let current: { notification: any; done: boolean } | null = null;
let ending: ReturnType<typeof setTimeout> | undefined;

const label = (s: State) => (s.approval ? "Waiting for your OK" : PHASES[s.phase]);

function detail(s: State, started: number): string {
  if (s.approval) return s.approval.title;
  if (s.phase === "recording") return "Speak now";
  const seconds = Math.round((Date.now() - started) / 1000);
  const time = seconds < 60 ? `${seconds} s` : `${Math.floor(seconds / 60)} min ${seconds % 60} s`;
  return s.phase === "thinking" && s.activity ? `${s.activity}, ${time}` : time;
}

function Live({ text }: { text: (s: State) => string }) {
  const [, redraw] = useState(0);
  useEffect(() => {
    const update = () => redraw((n) => n + 1);
    listeners.add(update);
    const timer = setInterval(update, 1000);
    return () => {
      listeners.delete(update);
      clearInterval(timer);
    };
  }, []);
  return <>{state && text(state)}</>;
}

/** Moving bars, so it is clear that work is still going on. */
const Bars = () => (
  <svg viewBox="0 0 40 40" width="40" height="40" fill="#ff7d5c">
    {[10, 22, 14, 24, 12].map((height, i) => (
      <rect key={i} x={6 + i * 6} width="4" rx="2" y={20 - height / 2} height={height}>
        <animate attributeName="height" values={`${height};6;${height}`} dur="1s" begin={`${i * 0.15}s`} repeatCount="indefinite" />
        <animate attributeName="y" values={`${20 - height / 2};17;${20 - height / 2}`} dur="1s" begin={`${i * 0.15}s`} repeatCount="indefinite" />
      </rect>
    ))}
  </svg>
);

function show(onClick: () => void): void {
  const started = Date.now();
  const shown: { notification: any; done: boolean } = { notification: null, done: false };
  const data = { title: <Live text={label} />, body: <Live text={(s) => detail(s, started)} />, logo: <Bars />, duration: LIMIT_MS, onClick };
  // Decky's toaster cannot keep a notification up, so this hands Steam the same thing Decky would, plus
  // fnNotificationResolved, which Steam polls to learn when to take it down. "decky" makes Decky draw it.
  const store = (window as any).NotificationStore;
  const id = store.m_nNextTestNotificationID++;
  shown.notification = {
    notificationID: id, nNotificationID: id, bNewIndicator: false, rtCreated: started, eType: MISC_TOAST, eSource: 1,
    nToastDurationMS: LIMIT_MS, data, decky: true,
    fnNotificationResolved: () => shown.done || Date.now() - started > LIMIT_MS,
  };
  // Without fnTray it leaves nothing behind in the notification list.
  store.ProcessNotification(
    { showToast: true, playSound: false, eFeature: 0, toastDurationMS: LIMIT_MS }, shown.notification, NEW);
  current = shown;
}

export function hideIndicator(): void {
  clearTimeout(ending);
  ending = undefined;
  if (!current) return;
  current.done = true;
  try {
    // Drops it if it was still queued behind another notification.
    (window as any).NotificationStore.ExpireToast(current.notification);
  } catch (e) {
    console.error("[VoiceMode] could not clear the indicator", e);
  }
  current = null;
}

/** Keep one notification on screen from the first word until the reply ends. */
export function updateIndicator(next: State, enabled: boolean, onClick: () => void): void {
  const before = last;
  last = next;
  if (next.phase === "idle") {
    ending ??= setTimeout(hideIndicator, LINGER_MS);
    return;
  }
  clearTimeout(ending);
  ending = undefined;
  state = next;
  listeners.forEach((update) => update());
  if (enabled) {
    if (current) return;
    try {
      show(onClick);
      return;
    } catch (e) {
      console.error("[VoiceMode] could not show the indicator", e);
    }
  } else {
    hideIndicator();
  }
  announce(before, next, onClick);
}

/** Brief notifications, for when the lasting one is off or unavailable. */
function announce(before: State | null, next: State, onClick: () => void): void {
  if (next.phase === "recording" && before?.phase !== "recording") {
    toaster.toast({ title: "Listening", body: "Speak now", duration: 1500, playSound: false });
  }
  if (next.approval && next.approval.id !== before?.approval?.id) {
    toaster.toast({ title: "Waiting for your OK", body: next.approval.title, onClick });
  }
}
