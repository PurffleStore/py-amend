import { groupChanges, sortChanges } from './changes';
import { Change, ModelDetail } from './models';

const change = (id: number, more: Partial<Change> = {}): Change => ({
  id, title: 'Text colour changed', what: `Heading ${id}`, kind: 'text', action: 'modified', before: '#000000', after: '#ff0000', is_color: true, page: 0, processed_page: 0,
  before_box: null, after_box: null, status: 'learned', reason: '', group: null, reproduced: null, ...more,
});
const model = (changes: Change[], evidence: [number, number][]): ModelDetail =>
  ({ rules: [{ enabled: false, evidence }], pairs: [{ changes }, { changes }] }) as unknown as ModelDetail;

describe('changes of a sample', () => {
  it('keeps consequences out of the main list and marks patterns that are switched off', () => {
    const sorted = sortChanges(model([change(1), change(2), change(3, { status: 'consequence' }), change(4, { status: 'not_learned' })], [[0, 2]]), 0);
    expect(sorted.main.map((c) => c.id)).toEqual([1, 2, 4]);
    expect(sorted.learned.map((c) => c.id)).toEqual([1]);
    expect(sorted.off.map((c) => c.id)).toEqual([2]);
    expect(sorted.consequence.map((c) => c.id)).toEqual([3]);
  });

  it('uses the evidence of the shown sample only', () => {
    expect(sortChanges(model([change(2)], [[0, 2]]), 1).learned.length).toBe(1);
  });

  it('shows equal changes and the parts of one object as one entry', () => {
    const groups = groupChanges([change(1), change(2), change(3, { after: '#0000ff' }), change(4, { group: 7, kind: 'shape' }), change(5, { group: 7, what: 'Key idea' })], []);
    expect(groups.map((g) => g.caption)).toEqual(['Heading 1 and 1 more', 'Heading 3', 'Key idea (2 parts)']);
    expect(groups[2].title).toBe('Object added');
  });

  it('does not merge two objects that were added separately', () => {
    expect(groupChanges([change(1, { action: 'added' }), change(2, { action: 'added' })], []).length).toBe(2);
  });
});
