import { Change, ModelDetail } from './models';

export type Outcome = 'learned' | 'off' | 'not_learned' | 'consequence';
export type ChangeFilter = 'main' | Outcome;

export interface ChangeGroup {
  changes: Change[];
  first: Change;
  outcome: Outcome;
  title: string;
  caption: string;
  /** Several parts that were added together as one object. */
  isObject: boolean;
}

export const OUTCOME_LABELS: Record<Outcome, string> = { learned: 'Learned', off: 'Not reused', not_learned: 'Not learned', consequence: 'Follows' };
export const FILTER_LABELS: Record<ChangeFilter, string> = {
  main: 'All changes', learned: 'Learned', off: 'Understood, not reused', not_learned: 'Not learned', consequence: 'Follow from other changes',
};

/** The changes of one example, sorted by what became of them. A learned change whose pattern is switched off is not reused. */
export function sortChanges(model: ModelDetail, pair: number): Record<ChangeFilter, Change[]> {
  const off = new Set(model.rules.filter((r) => !r.enabled).flatMap((r) => r.evidence.filter((e) => e[0] === pair).map((e) => e[1])));
  const sorted: Record<ChangeFilter, Change[]> = { main: [], learned: [], off: [], not_learned: [], consequence: [] };
  for (const change of model.pairs[pair]?.changes ?? []) {
    sorted[change.status === 'learned' && off.has(change.id) ? 'off' : change.status].push(change);
    if (change.status !== 'consequence') {
      sorted.main.push(change);
    }
  }
  return sorted;
}

/** Equal changes to several elements, and the parts of one added object, are shown as one entry. */
export function groupChanges(changes: Change[], off: Change[]): ChangeGroup[] {
  const groups = new Map<string, Change[]>();
  for (const c of changes) {
    const key = c.group != null ? `group ${c.group}` : JSON.stringify([c.title, c.before, c.after, c.status, c.action === 'modified' ? '' : c.id]);
    groups.set(key, [...(groups.get(key) ?? []), c]);
  }
  const notReused = new Set(off);
  return [...groups.values()].map((list) => {
    const first = list[0];
    const isObject = first.group != null;
    const what = isObject ? (list.find((c) => c.kind === 'text') ?? first).what : first.what;
    const more = list.length > 1 ? (isObject ? ` (${list.length} parts)` : ` and ${list.length - 1} more`) : '';
    return { changes: list, first, isObject, outcome: notReused.has(first) ? 'off' : first.status, title: isObject ? 'Object added' : first.title, caption: what + more };
  });
}
