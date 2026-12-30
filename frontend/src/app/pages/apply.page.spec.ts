import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { of } from 'rxjs';

import { ApiService } from '../core/api.service';
import { ModelStore } from '../core/model-store';
import { Wishes } from '../core/models';
import { ApplyPage } from './apply.page';

const MODEL = { id: 'm1', name: 'Schools', created: '2026-01-01T00:00:00+00:00', pairs: [] };
const UNSURE = { key: 'r1|1|Lakeside Hospital|1', page: 0, box: [0, 0, 1, 1], element: 'Lakeside Hospital', what: 'highlight', probability: 0.41 };

const READ: Wishes = { understood: ['Enlarge 2 red marked areas.'], ignored: [{ text: 'Sing a song.', why: 'I did not understand this.' }], has_effect: true };
const UNUSED: Wishes = { understood: [], ignored: [{ text: 'The reference PDF', why: 'I found no markings in it.' }], has_effect: false };

function open(unsure: unknown[], wishes: Wishes | null = null, instructions = '') {
  const apply = vi.fn((_document: string, _model: string, _texts: object, _accepted: string[]) => of({ steps: [], notes: [] }));
  const readWishes = vi.fn((_id: string, _text: string, _isOnly: boolean, _reference: File | null) => of(wishes));
  const api = {
    readWishes,
    upload: () => of({ id: 'd1', name: 'new.pdf' }), document: () => of({ sizes: [[1, 1]] }), plan: () => of({ steps: [], notes: [], questions: [], unsure }), apply,
  };
  const store = { models: () => [MODEL], selected: () => MODEL, selectedId: () => 'm1', loading: () => false, error: () => null, detail: () => null, select: () => undefined, load: () => undefined, reload: () => undefined };
  TestBed.configureTestingModule({ imports: [ApplyPage], providers: [provideRouter([{ path: 'apply', children: [] }]), { provide: ApiService, useValue: api }, { provide: ModelStore, useValue: store }] });
  const fixture = TestBed.createComponent(ApplyPage);
  fixture.componentInstance.chooseFile(new File(['x'], 'new.pdf'));
  fixture.componentInstance.writeInstructions(instructions);
  fixture.componentInstance.process();
  fixture.detectChanges();
  return { apply, readWishes, fixture, element: fixture.nativeElement as HTMLElement };
}

describe('Process a PDF', () => {
  it('asks about uncertain places and sends only the ticked ones', async () => {
    const { apply, fixture, element } = open([UNSURE, { ...UNSURE, key: 'other', element: 'Robert King' }]);
    expect(apply).not.toHaveBeenCalled();
    expect(element.textContent).toContain('Lakeside Hospital');
    expect(element.textContent).toContain('41% sure');
    await fixture.whenStable();
    element.querySelector<HTMLInputElement>('.unsure input')!.click();
    fixture.detectChanges();
    element.querySelector<HTMLButtonElement>('.questions button')!.click();
    expect(apply.mock.calls[0][3]).toEqual([UNSURE.key]);
  });

  it('goes on without a question when the model is sure', () => {
    expect(open([]).apply).toHaveBeenCalledTimes(1);
  });

  it('goes straight on after reading the instructions and markings', () => {
    const { apply, readWishes, element } = open([], READ, ' Enlarge all the marked areas. ');
    expect(readWishes).toHaveBeenCalledExactlyOnceWith('d1', 'Enlarge all the marked areas.', false, null);
    expect(element.querySelector('.questions')).toBeNull();
    expect(apply).toHaveBeenCalledTimes(1);
  });

  it('does not process the PDF when nothing that was asked for can be used', () => {
    const { apply, element } = open([], UNUSED, 'Follow the markings.');
    expect(apply).not.toHaveBeenCalled();
    expect(element.textContent).toContain('was not processed');
    expect(element.textContent).toContain('I found no markings in it.');
  });
});
