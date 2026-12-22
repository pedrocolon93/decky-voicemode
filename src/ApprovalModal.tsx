import { ConfirmModal, Focusable, TextField } from "@decky/ui";
import { useState } from "react";
import { Approval, answerApproval } from "./backend";

/** Asks the user to allow one action. Without an answer, the backend refuses it after a while. */
export function ApprovalModal({ approval, onError, closeModal }: {
  approval: Approval; onError: (e: unknown) => void; closeModal?: () => void;
}) {
  const [password, setPassword] = useState("");
  const answer = (allow: boolean) => {
    answerApproval(approval.id, allow, allow ? password : "").catch(onError);
    closeModal?.();
  };
  return (
    <ConfirmModal
      strTitle={approval.title}
      strOKButtonText="Allow once"
      strCancelButtonText="Don't allow"
      bOKDisabled={approval.password && !password}
      onOK={() => answer(true)}
      onCancel={() => answer(false)}
      closeModal={closeModal}
    >
      <Focusable
        noFocusRing={false}
        onActivate={() => {}}
        style={{
          maxHeight: "35vh", overflowY: "auto", padding: 10, marginBottom: 12, borderRadius: 4,
          background: "rgba(0, 0, 0, 0.35)", fontFamily: "monospace", fontSize: 14,
          whiteSpace: "pre-wrap", overflowWrap: "anywhere",
        }}
      >
        {approval.detail}
      </Focusable>
      {approval.password && (
        <TextField
          label="Your Deck's password"
          description={approval.problem || "Used for this command only. The agent never sees it."}
          value={password}
          bIsPassword
          onChange={(e) => setPassword(e.target.value)}
        />
      )}
    </ConfirmModal>
  );
}
