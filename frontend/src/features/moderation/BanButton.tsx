import { Ban as BanIcon, Undo2 } from "lucide-react";
import { useState } from "react";
import { Button } from "../../ui/Button.js";
import { ReasonDialog } from "./ReasonDialog.js";

export interface BanButtonProps {
  handle: string;
  /** Whether they are banned now: the button then lifts the ban. */
  banned: boolean;
  /** Called with the reason once the moderator confirms. The caller sends it and says how it went. */
  onConfirm: (reason: string) => void;
}

/**
 * "Ban" or "Lift the ban", with the dialog that asks why. It is shown only
 * where `GET /mod/users/{handle}` says this moderator may do it.
 */
export function BanButton({ handle, banned, onConfirm }: BanButtonProps) {
  const [asking, setAsking] = useState(false);
  return (
    <>
      <Button
        size="sm"
        variant={banned ? "secondary" : "danger"}
        icon={banned ? <Undo2 size={14} aria-hidden /> : <BanIcon size={14} aria-hidden />}
        aria-label={banned ? `Lift the ban on ${handle}` : `Ban ${handle}`}
        onClick={() => setAsking(true)}
      >
        {banned ? "Lift the ban" : "Ban"}
      </Button>
      {asking ? (
        <ReasonDialog
          title={banned ? `Lift the ban on ${handle}?` : `Ban ${handle}?`}
          confirmLabel={banned ? "Lift the ban" : "Ban them"}
          danger={!banned}
          onConfirm={onConfirm}
          onClose={() => setAsking(false)}
        >
          <p>
            {banned
              ? "Their evidence and verifications count again at once. They sign in again themselves."
              : "They are signed out everywhere at once. While the ban lasts their evidence and verifications stop counting and their page can't be found. Their second looks and votes keep counting as they were given, so that a ban says nothing of how they answered: to undo those on a finding, hide it or ask for fresh second looks. Their findings and comments stay."}
          </p>
        </ReasonDialog>
      ) : null}
    </>
  );
}
