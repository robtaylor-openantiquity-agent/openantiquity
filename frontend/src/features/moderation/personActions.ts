/**
 * What a moderator is offered for one person, from what `GET
 * /mod/users/{handle}` says this moderator may do: the roles they may give,
 * whether they may ban or lift a ban, and one plain sentence for each other
 * thing, grouped by why it isn't allowed. The server decides every one of
 * them (`services.actions.person_actions`). The sentences are the client's,
 * because the API gives only each refusal's code.
 */

import { listWords } from "../../ui/listWords.js";
import { lowerFirst } from "../finding/describe.js";
import { pointsWords } from "../people/describe.js";
import { roleWords } from "../people/roles.js";
import { TRUSTED_AT } from "./access.js";
import type { ModPerson } from "./api.js";

export interface Refusal {
  /** What isn't allowed, such as "Moderator or admin", or null when it is everything. */
  what: string | null;
  why: string;
}

export interface PersonOffer {
  /** The roles this moderator may give them, in the order the server lists them. */
  roles: string[];
  /** The ban this moderator may set or lift, or null for neither. */
  ban: "ban" | "unban" | null;
  /** Each thing that isn't allowed, grouped by why, in the order they come. */
  refusals: Refusal[];
}

/**
 * Refusals that need no sentence: the role they have now, and the ban that
 * is already as it would be made, since the other one is what is offered.
 */
const UNSAID = new Set(["current_role", "already_banned", "not_banned"]);

/** Why one thing isn't allowed, in a sentence, by the code the server gives. */
function refusalWords(reason: string | null, person: ModPerson): string {
  switch (reason) {
    case "user_not_found":
      return "Their account is deleted, so nothing can be changed.";
    case "ban_forbidden":
      return "Nobody does this to themselves or to an admin, and only an admin does it to a moderator.";
    case "role_change_forbidden":
      return "Nobody changes their own role, admins are made outside OpenAntiquity, and only an admin makes or unmakes a moderator.";
    case "user_banned":
      return "Their role can't change while they're banned.";
    case "not_eligible":
      return `A member needs ${TRUSTED_AT} points to be made trusted, and they have ${pointsWords(person.reputation)}.`;
    default:
      return "OpenAntiquity doesn't allow this just now.";
  }
}

/** "Member, trusted member or archaeologist". */
function whatWords(names: readonly string[]): string {
  return listWords(
    names.map((name, index) => (index === 0 ? name : lowerFirst(name))),
    "or",
  );
}

export function personOffer(person: ModPerson): PersonOffer {
  const { actions } = person;
  const roles = Object.entries(actions.roles);
  const banAction = person.banned ? actions.unban : actions.ban;
  const refused: Array<{ what: string; reason: string | null }> = [];
  if (!banAction.allowed && !UNSAID.has(banAction.reason ?? "")) {
    refused.push({ what: person.banned ? "Lift the ban" : "Ban", reason: banAction.reason });
  }
  for (const [role, action] of roles) {
    if (!action.allowed && !UNSAID.has(action.reason ?? ""))
      refused.push({ what: roleWords(role).label, reason: action.reason });
  }

  const groups = new Map<string | null, string[]>();
  for (const { what, reason } of refused) groups.set(reason, [...(groups.get(reason) ?? []), what]);
  const allowedRoles = roles.filter(([, action]) => action.allowed).map(([role]) => role);
  const ban = banAction.allowed ? (person.banned ? "unban" : "ban") : null;
  const everything = groups.size === 1 && allowedRoles.length === 0 && ban === null;
  return {
    roles: allowedRoles,
    ban,
    refusals: [...groups].map(([reason, names]) => ({
      what: everything ? null : whatWords(names),
      why: refusalWords(reason, person),
    })),
  };
}
