import { ToolOptions } from './api.service';
import { Box, PdfElement } from './models';
import { Tool } from './tools';

/** What the user wants to change on one element: new values, or null to remove it. */
export type Draft = ToolOptions | null;
export type Drafts = ReadonlyMap<number, Draft>;
/** Something new: drawn on a page, or done with whole pages. The numbers are negative, so they never meet those of elements. */
export interface Addition { id: number; tool: Tool; page: number; box: Box | null; options: ToolOptions; file: File | null }
export interface Pending { edits: Drafts; additions: readonly Addition[] }
/** The changes not applied yet, step by step, so that each can be taken back. Typing in one property is one step. */
export interface DraftStep { key: string; pending: Pending }

const NONE: Pending = { edits: new Map(), additions: [] };
/** Tools that can be used several times before the changes are applied; of the others only the last use counts. */
const REPEATABLE = ['blank', 'append'];
const PLACE = ['left', 'top', 'width', 'height'];
/** Points; a side that moved less stood still and was only rounded. */
const STILL = 0.2;

export const latest = (steps: DraftStep[]): Pending => steps.at(-1)?.pending ?? NONE;

/** Adds a step. A draft without any change takes the element off the list. */
export function withDraft(steps: DraftStep[], id: number, draft: Draft): DraftStep[] {
  const { edits, additions } = latest(steps);
  const drafts = new Map(edits);
  const before = drafts.get(id);
  const isEmpty = draft !== null && !Object.keys(draft).length;
  if (isEmpty && before === undefined) return steps;
  if (isEmpty) { drafts.delete(id); } else { drafts.set(id, draft); }
  const names = new Set([...Object.keys(before ?? {}), ...Object.keys(draft ?? {})].filter((n) => before?.[n] !== draft?.[n]));
  const key = draft && names.size === 1 ? `${id}:${[...names][0]}` : '';
  const kept = key && steps.at(-1)?.key === key ? steps.slice(0, -1) : steps;
  return [...kept, { key, pending: { edits: drafts, additions } }];
}

/** Several elements in one step: null removes them, undefined takes back what was planned for them. */
export function withDrafts(steps: DraftStep[], ids: number[], draft: null | undefined): DraftStep[] {
  const { edits, additions } = latest(steps);
  const drafts = new Map(edits);
  for (const id of ids) { if (draft === undefined) { drafts.delete(id); } else { drafts.set(id, draft); } }
  return [...steps, { key: '', pending: { edits: drafts, additions } }];
}

/** Adds something new, or puts it in the place of what it was before. */
export function withAddition(steps: DraftStep[], addition: Addition): DraftStep[] {
  const { edits, additions } = latest(steps);
  const isOnlyOne = !addition.tool.draw && !REPEATABLE.includes(addition.tool.kind);
  const rest = additions.filter((a) => !(isOnlyOne && a.tool.kind === addition.tool.kind && a.id !== addition.id));
  const isKnown = rest.some((a) => a.id === addition.id);
  return [...steps, { key: '', pending: { edits, additions: isKnown ? rest.map((a) => (a.id === addition.id ? addition : a)) : [...rest, addition] } }];
}

export function withoutAddition(steps: DraftStep[], id: number): DraftStep[] {
  const { edits, additions } = latest(steps);
  return [...steps, { key: '', pending: { edits, additions: additions.filter((a) => a.id !== id) } }];
}

/** The draft after the element was dragged to `box`. Only sides that really moved are changed. */
export function placed(e: PdfElement, draft: Draft | undefined, box: Box, canResize: boolean): ToolOptions {
  const rest = Object.fromEntries(Object.entries(draft ?? {}).filter(([name]) => !PLACE.includes(name)));
  const [x0, y0, x1, y1] = e.box;
  const sides: [string, number, number][] = [['left', box[0], x0], ['top', box[1], y0]];
  if (canResize) sides.push(['width', box[2] - box[0], x1 - x0], ['height', box[3] - box[1], y1 - y0]);
  return { ...rest, ...Object.fromEntries(sides.filter(([, now, was]) => Math.abs(now - was) >= STILL).map(([name, now]) => [name, now])) };
}

/** Where the element will be once its draft is applied. */
export function draftBox(e: PdfElement, draft: Draft | undefined): Box {
  const [x0, y0, x1, y1] = e.box;
  const value = (name: string, now: number) => Number(draft?.[name] ?? now);
  const left = value('left', x0), top = value('top', y0);
  return [left, top, left + value('width', x1 - x0), top + value('height', y1 - y0)];
}
