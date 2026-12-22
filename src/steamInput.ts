import { steamButton } from "./backend";

// Steam's button ids, mapped to the names the backend uses.
const NAMES: Record<number, string> = {
  0: "A", 1: "B", 2: "X", 3: "Y",
  4: "Up", 5: "Right", 6: "Down", 7: "Left",
  8: "Menu", 9: "View",
  25: "L3", 28: "L2", 29: "R2", 30: "L1", 31: "R1",
  32: "L5", 33: "R5", 34: "Steam", 41: "R3", 44: "L4", 45: "R4",
};

function forwardSteamInput(): () => void {
  const send = (button: unknown, pressed: unknown) => {
    const name = NAMES[button as number];
    if (name) steamButton(name, Boolean(pressed)).catch(() => {});
  };
  // Steam has used both (controller, button, pressed) arguments and a list of {nA, bS} messages.
  const onInput = (...args: any[]) => {
    if (Array.isArray(args[0])) {
      for (const message of args[0]) send(message?.nA, message?.bS);
    } else {
      send(args[1], args[2]);
    }
  };
  const registration = (window as any).SteamClient?.Input?.RegisterForControllerInputMessages?.(onInput);
  return () => registration?.unregister?.();
}

let stop: (() => void) | null = null;

/** Forward Steam's controller events to the backend, only while it needs them. */
export function setSteamInput(enabled: boolean): void {
  if (enabled && !stop) stop = forwardSteamInput();
  if (!enabled && stop) {
    stop();
    stop = null;
  }
}
