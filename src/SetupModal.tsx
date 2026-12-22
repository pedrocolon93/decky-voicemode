import { DialogButton, Field, Focusable, ModalRoot, ProgressBarWithInfo } from "@decky/ui";
import { addEventListener, removeEventListener, toaster } from "@decky/api";
import { useCallback, useEffect, useState } from "react";
import {
  Part, SetupProgress, SetupStatus, setupCancel, setupInstall, setupSignInCodex, setupStatus,
} from "./backend";

const PARTS: { id: Part; label: string; about: string }[] = [
  { id: "speech", label: "Speech on this Deck", about: "Listens and speaks without the internet. About 1.1 GB." },
  { id: "claude", label: "Claude Code", about: "Needs a Claude account." },
  { id: "codex", label: "Codex", about: "Needs a ChatGPT account. About 200 MB." },
  { id: "opencode", label: "OpenCode", about: "Has free models that need no account. About 130 MB." },
];

const showError = (e: unknown) => {
  toaster.toast({ title: "VoiceMode setup", body: e instanceof Error ? e.message : String(e) });
};

export function SetupModal({ onDone, closeModal }: { onDone: () => void; closeModal?: () => void }) {
  const [status, setStatus] = useState<SetupStatus | null>(null);
  const [progress, setProgress] = useState<SetupProgress | null>(null);

  const refresh = useCallback(() => {
    setupStatus().then((s) => {
      setStatus(s);
      setProgress(s.progress);
    }, showError);
  }, []);

  useEffect(() => {
    refresh();
    const listener = addEventListener<[SetupProgress]>("voicemode_setup", (next) => {
      setProgress(next);
      if (!next.step) refresh(); // A step just ended.
    });
    return () => {
      removeEventListener("voicemode_setup", listener);
    };
  }, [refresh]);

  const close = () => {
    onDone();
    closeModal?.();
  };
  const running = Boolean(progress?.step);

  return (
    <ModalRoot closeModal={close} onCancel={close}>
      <h2 style={{ marginTop: 0 }}>Set up speech and agents</h2>
      <div style={{ marginBottom: 12, opacity: 0.8 }}>
        You need speech, here or on another computer, and at least one agent. Nothing here needs the sudo password.
      </div>
      {progress?.error && <Field label="That didn't work" description={progress.error} />}
      {progress?.step === "codex-sign-in" && (
        <Field
          label={progress.code ? `Code: ${progress.code}` : "Getting a code"}
          description={progress.url && `On your phone or computer, open ${progress.url} and enter the code.`}
        />
      )}
      {running && progress?.step !== "codex-sign-in" && (
        <ProgressBarWithInfo
          nProgress={progress?.percent ?? 0}
          sOperationText={PARTS.find((p) => p.id === progress?.step)?.label}
          description={progress?.message}
        />
      )}
      {!status && <Field label="Checking what is installed" />}
      {status &&
        PARTS.map(({ id, label, about }) => {
          const { installed, problem } = status.parts[id];
          const signIn = id === "codex" && installed && Boolean(problem);
          return (
            <Field
              key={id}
              label={label}
              description={installed ? problem || "Ready" : about}
              childrenContainerWidth="min"
              bottomSeparator="standard"
            >
              {(!installed || signIn) && (
                <DialogButton
                  disabled={running}
                  onClick={() => (signIn ? setupSignInCodex() : setupInstall(id)).catch(showError)}
                >
                  {signIn ? "Sign in" : "Install"}
                </DialogButton>
              )}
            </Field>
          );
        })}
      <Focusable style={{ display: "flex", gap: 8, marginTop: 16 }}>
        {running && <DialogButton onClick={() => setupCancel().catch(showError)}>Cancel setup</DialogButton>}
        <DialogButton onClick={close}>{running ? "Continue in the background" : "Close"}</DialogButton>
      </Focusable>
    </ModalRoot>
  );
}
