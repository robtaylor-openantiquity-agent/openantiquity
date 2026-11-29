import type { Page, Route } from "@playwright/test";
import type { Action, Eligible, ModPerson, Report } from "../../src/features/moderation/api.js";
import type { Profile } from "../../src/features/people/api.js";
import type { QueuedMedia } from "../../src/features/photos/api.js";
import { BANNED_ACTIONS, MEMBER_ACTIONS } from "../../src/test/fixtures/people.js";

/**
 * Stand-ins, in fixture mode, for people's pages, reports and everything
 * under `/mod`: the report queue, hiding and showing again, the photo queue,
 * the members who could be trusted, one person as a moderator sees them,
 * roles, bans and the log. Every write is kept in `sent`, by route, such as
 * "POST /reports" or "POST /mod/comments/501/hide".
 */
export interface FakeModeration {
  sent: Record<string, unknown[]>;
}

export interface ModerationState {
  reports?: Report[];
  photos?: QueuedMedia[];
  eligible?: Eligible[];
  actions?: Action[];
  /**
   * People as `GET /mod/users/{handle}` sends them to this moderator, by
   * handle, in the backend's own shapes (`modPersonFixture` and the like). A
   * handle not here is answered as the backend answers one nobody has.
   */
  persons?: Record<string, ModPerson>;
  /** A refusal of every `GET /mod/users/{handle}`, as the backend sends it for who is asking. */
  personRefusal?: { status: number; code: string; message: string };
  /** People's pages by handle, with their lists. */
  people?: Record<string, { profile: Profile; findings?: unknown[]; helped?: unknown[]; points?: unknown[] }>;
}

function json(route: Route, body: unknown, status = 200): Promise<void> {
  return route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
}

const page = (items: unknown[]) => ({ items, next_cursor: null });

export async function fakeModeration(browserPage: Page, state: ModerationState = {}): Promise<FakeModeration> {
  const sent: Record<string, unknown[]> = {};
  let reports = [...(state.reports ?? [])];
  let photos = [...(state.photos ?? [])];
  let eligible = [...(state.eligible ?? [])];
  const actions = [...(state.actions ?? [])];
  const persons: Record<string, ModPerson> = { ...(state.persons ?? {}) };

  function record(route: Route, name: string): void {
    const body = route.request().postData() ? route.request().postDataJSON() : null;
    sent[name] = [...(sent[name] ?? []), body];
  }

  await browserPage.route(
    /^https?:\/\/localhost(?::\d+)?\/api\/v1\/(mod|reports|users)(\/[^?#]*)?(?:\?|$)/,
    (route) => {
      const url = new URL(route.request().url());
      const method = route.request().method();
      const path = url.pathname.replace(/^\/api\/v1/, "");
      const name = `${method} ${path}`;

      if (name === "POST /reports") {
        record(route, name);
        const body = route.request().postDataJSON() as { target_kind: string; target_id: string; reason: string };
        return json(route, { id: 900, ...body, created_at: new Date().toISOString() }, 201);
      }
      if (name === "GET /mod/reports") {
        const reason = url.searchParams.get("reason");
        return json(route, page(reports.filter((report) => reason === null || report.reason === reason)));
      }
      let match = /^\/mod\/reports\/(\d+)\/resolve$/.exec(path);
      if (match && method === "POST") {
        record(route, name);
        const report = reports.find((entry) => String(entry.id) === match?.[1]);
        reports = reports.filter((entry) => entry.target.id !== report?.target.id);
        return json(route, { report, resolved: 1 });
      }
      match = /^\/mod\/([a-z]+)\/([^/]+)\/(hide|unhide)$/.exec(path);
      if (match && method === "POST") {
        record(route, name);
        const hidden = match[3] === "hide";
        return json(route, {
          target_kind: match[1],
          target_id: decodeURIComponent(match[2] ?? ""),
          hidden,
          hidden_at: hidden ? new Date().toISOString() : null,
        });
      }
      if (name === "GET /mod/media") return json(route, page(photos));
      match = /^\/mod\/media\/(\d+)\/(approve|reject)$/.exec(path);
      if (match && method === "POST") {
        record(route, name);
        const photo = photos.find((entry) => String(entry.id) === match?.[1]);
        photos = photos.filter((entry) => entry !== photo);
        return json(route, { ...photo, approved: match[2] === "approve", rejected: match[2] === "reject" });
      }
      if (name === "GET /mod/users/eligible") return json(route, page(eligible));
      match = /^\/mod\/users\/([^/]+)\/role$/.exec(path);
      if (match && method === "PUT") {
        record(route, name);
        const handle = decodeURIComponent(match[1] ?? "");
        const member = eligible.find((entry) => entry.user.handle === handle);
        eligible = eligible.filter((entry) => entry !== member);
        const role = (route.request().postDataJSON() as { role: ModPerson["role"] }).role;
        const person = persons[handle];
        if (person) persons[handle] = { ...person, role };
        return json(route, { ...(member?.user ?? person), role });
      }
      match = /^\/mod\/users\/([^/]+)\/(ban|unban)$/.exec(path);
      if (match && method === "POST") {
        record(route, name);
        const handle = decodeURIComponent(match[1] ?? "");
        const person = persons[handle];
        const banning = match[2] === "ban";
        if (person) {
          // Afterwards the backend says what may be done now: lift the ban, or ban again and change a role.
          persons[handle] = {
            ...person,
            banned: banning,
            banned_at: banning ? new Date().toISOString() : null,
            actions: banning ? BANNED_ACTIONS : MEMBER_ACTIONS,
          };
        }
        const { actions: _actions, deleted: _deleted, ...user } = persons[handle] ?? ({} as Partial<ModPerson>);
        return json(route, { user, sessions_ended: banning ? 1 : 0 });
      }
      match = /^\/mod\/users\/([^/]+)$/.exec(path);
      if (match && method === "GET") {
        if (state.personRefusal) {
          const { status, code, message } = state.personRefusal;
          return json(route, { error: { code, message, request_id: "e2e" } }, status);
        }
        const person = persons[decodeURIComponent(match[1] ?? "")];
        if (!person) {
          return json(
            route,
            { error: { code: "user_not_found", message: "There's nobody with that handle.", request_id: "e2e" } },
            404,
          );
        }
        return json(route, person);
      }
      if (name === "GET /mod/actions") {
        const kind = url.searchParams.get("target_kind");
        const ref = url.searchParams.get("target_id");
        return json(
          route,
          page(actions.filter((entry) => kind === null || (entry.target.kind === kind && entry.target.ref === ref))),
        );
      }

      match = /^\/users\/([^/]+)(\/[a-z]+)?$/.exec(path);
      if (match && method === "GET") {
        const person = state.people?.[decodeURIComponent(match[1] ?? "")];
        if (!person) return json(route, { error: { code: "user_not_found", message: "Nobody by that handle." } }, 404);
        switch (match[2]) {
          case undefined:
            return json(route, person.profile);
          case "/findings":
            return json(route, page(person.findings ?? []));
          case "/contributions":
            return json(route, page(url.searchParams.get("kind") === "second_look" ? [] : (person.helped ?? [])));
          case "/points":
            return json(route, page(person.points ?? []));
        }
      }
      return route.fallback();
    },
  );
  return { sent };
}
