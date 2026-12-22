import { Focusable, ModalRoot, showModal } from "@decky/ui";
import { CSSProperties, useEffect, useRef } from "react";
import { Turn } from "./backend";

const BOX_HEIGHT = 150;
const nameOf = (turn: Turn) => (turn.role === "user" ? "You" : turn.name || "Claude");
const nameStyle: CSSProperties = { opacity: 0.6, fontSize: 11 };
const textStyle: CSSProperties = { whiteSpace: "pre-wrap", overflowWrap: "anywhere" };

/** Break text into pieces small enough that moving focus with the D-pad scrolls smoothly. */
function pieces(text: string): string[] {
  const out: string[] = [];
  for (const line of text.split(/\n+/)) {
    let rest = line.trim();
    while (rest.length > 300) {
      const cut = rest.lastIndexOf(" ", 300);
      const end = cut > 0 ? cut : 300;
      out.push(rest.slice(0, end));
      rest = rest.slice(end).trim();
    }
    if (rest) out.push(rest);
  }
  return out;
}

function FullConversation({ turns, closeModal }: { turns: Turn[]; closeModal?: () => void }) {
  return (
    <ModalRoot closeModal={closeModal} onCancel={closeModal}>
      <div style={{ maxHeight: "65vh", overflowY: "auto" }}>
        {turns.map((turn, i) => (
          <div key={i} style={{ marginBottom: 12 }}>
            <div style={nameStyle}>{nameOf(turn)}</div>
            {pieces(turn.text).map((piece, j) => (
              <Focusable key={j} noFocusRing={false} onActivate={() => {}} style={{ ...textStyle, padding: "3px 4px" }}>
                {piece}
              </Focusable>
            ))}
          </div>
        ))}
      </div>
    </ModalRoot>
  );
}

/** A fixed-height view that always shows the latest words. Activating it opens everything. */
export function Conversation({ turns }: { turns: Turn[] }) {
  const box = useRef<HTMLDivElement>(null);
  const last = turns[turns.length - 1];
  useEffect(() => {
    if (box.current) box.current.scrollTop = box.current.scrollHeight;
  }, [turns.length, last?.text]);

  return (
    <Focusable
      onActivate={() => turns.length && showModal(<FullConversation turns={turns} />)}
      onOKActionDescription="Open conversation"
      style={{ width: "100%" }}
    >
      <div
        ref={box}
        style={{
          height: BOX_HEIGHT, overflowY: "auto", boxSizing: "border-box", padding: 8, borderRadius: 4,
          background: "rgba(0, 0, 0, 0.25)", fontSize: 13, lineHeight: 1.35,
        }}
      >
        {turns.length === 0 && <div style={{ opacity: 0.6 }}>Your conversation will show up here.</div>}
        {turns.slice(-6).map((turn, i) => (
          <div key={i} style={{ marginBottom: 8 }}>
            <div style={nameStyle}>{nameOf(turn)}</div>
            <div style={textStyle}>{turn.text.trim()}</div>
          </div>
        ))}
      </div>
    </Focusable>
  );
}
