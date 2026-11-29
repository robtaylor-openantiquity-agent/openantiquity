/**
 * Help wanted's requests: `GET /review/tasks`, the open next steps across
 * findings grouped by code. Without a code, every group with its first
 * page, and the evidence step's count of findings by each strand they lack;
 * with one, that group alone, paged by its cursor, and with a strand too,
 * only the findings lacking it. A step that a second look meets comes with
 * no finding and no step, as blind as a review card (Decision 0008), and the
 * panel sends people to the queue for those.
 */

import { apiFetch } from "../../api/client.js";
import type { components } from "../../api/schema.js";

type Schemas = components["schemas"];

export type TaskGroups = Schemas["TaskGroups"];
export type TaskGroup = Schemas["TaskGroupOut"];
export type TaskItem = Schemas["TaskItem"];
export type TaskCode = Schemas["NextStepCode"];

/** How many tasks a kind's list brings at a time. */
export const TASKS_PER_PAGE = 50;

/**
 * Every group's count. The overview lists no findings, so it asks for one
 * task each, which gives a step code with no words a prompt to show.
 */
export function fetchTaskGroups(signal?: AbortSignal): Promise<TaskGroups> {
  return apiFetch<TaskGroups>("/review/tasks", { query: { limit: 1 }, signal });
}

/** One group's tasks, or for the evidence step one strand's, a page at a time. */
export function fetchTaskGroup(
  code: TaskCode,
  strand: string | null,
  cursor: string | null,
  signal?: AbortSignal,
): Promise<TaskGroups> {
  const query: Record<string, string | number> = { code, limit: TASKS_PER_PAGE };
  if (strand) query.strand = strand;
  if (cursor) query.cursor = cursor;
  return apiFetch<TaskGroups>("/review/tasks", { query, signal });
}
