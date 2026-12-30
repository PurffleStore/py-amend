import { Addition, DraftStep, draftBox, latest, placed, withAddition, withDraft, withDrafts, withoutAddition } from './drafts';
import { PdfElement } from './models';
import { TOOLS } from './tools';

const element: PdfElement = { id: 1, kind: 'image', page: 0, box: [10, 10, 60, 40], label: '', fields: [] };

describe('Changes that are not applied yet', () => {
  it('keeps the last state of every element and every step', () => {
    let steps: DraftStep[] = [];
    steps = withDraft(steps, 1, { left: 20, top: 5 });
    steps = withDraft(steps, 2, null);
    expect([...latest(steps).edits]).toEqual([[1, { left: 20, top: 5 }], [2, null]]);
    expect([...latest(steps.slice(0, -1)).edits]).toEqual([[1, { left: 20, top: 5 }]]);
  });

  it('takes typing in one property as one step', () => {
    let steps = withDraft([], 1, { text: 'R' });
    steps = withDraft(steps, 1, { text: 'Ra' });
    expect(steps.length).toBe(1);
    expect(withDraft(steps, 1, { text: 'Ra', size: 12 }).length).toBe(2);
  });

  it('forgets an element that is as it was', () => {
    expect(withDraft([], 1, {})).toEqual([]);
    expect(latest(withDraft(withDraft([], 1, { size: 12 }), 1, {})).edits.size).toBe(0);
  });

  it('changes only the sides that were moved and keeps other changes', () => {
    expect(placed(element, { color: '#ff0000', left: 90 }, [10.04, 20, 60.04, 50], true)).toEqual({ color: '#ff0000', top: 20 });
    expect(placed(element, undefined, [10, 10, 80, 40], true)).toEqual({ width: 70 });
    expect(placed(element, undefined, [30, 10, 90, 40], false)).toEqual({ left: 30 });
  });

  it('keeps new things beside the edits', () => {
    const addition = (id: number, kind: string): Addition => ({ id, tool: TOOLS.find((t) => t.kind === kind)!, page: 0, box: null, options: {}, file: null });
    let steps = withDraft([], 1, { size: 12 });
    for (const a of [addition(-1, 'enlarge'), addition(-2, 'enlarge'), addition(-3, 'order'), addition(-4, 'order'), addition(-5, 'blank'), addition(-6, 'blank')]) steps = withAddition(steps, a);
    expect(latest(steps).additions.map((a) => a.id)).toEqual([-1, -2, -4, -5, -6]);       // a new page order replaces the one before
    steps = withAddition(steps, { ...addition(-1, 'enlarge'), page: 3 });
    steps = withDrafts(withoutAddition(steps, -2), [7, 8], null);
    expect(latest(steps).additions.map((a) => [a.id, a.page])).toEqual([[-1, 3], [-4, 0], [-5, 0], [-6, 0]]);
    expect([...latest(steps).edits]).toEqual([[1, { size: 12 }], [7, null], [8, null]]);
    expect([...latest(withDrafts(steps, [7, 8], undefined)).edits.keys()]).toEqual([1]);
  });

  it('tells where the element will be', () => {
    expect(draftBox(element, { left: 20, width: 10 })).toEqual([20, 10, 30, 40]);
    expect(draftBox(element, null)).toEqual(element.box);
  });
});
