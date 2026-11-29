import { CircleUser } from "lucide-react";
import { Button } from "../../ui/Button.js";
import { EmptyState } from "../../ui/EmptyState.js";
import { useAccountUi } from "../account/requireAccount.js";

/** Asks someone who hasn't finished joining to do that before moderating, with the button that opens it. */
export function FinishJoiningFirst() {
  return (
    <EmptyState
      icon={<CircleUser size={22} />}
      title="Finish joining first"
      action={
        <Button variant="primary" onClick={() => useAccountUi.getState().openWelcome()}>
          Finish joining
        </Button>
      }
    >
      <p>Moderating means acting under the contributor terms, which you accept when you finish joining.</p>
    </EmptyState>
  );
}
