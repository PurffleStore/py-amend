import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { of } from 'rxjs';

import { ApiService } from '../core/api.service';
import { ModelStore } from '../core/model-store';
import { Correction, ModelDetail } from '../core/models';
import { TrainPage } from './train.page';

const detail = (instructions: string) => ({ info: { id: 'm', name: 'M', created: '', pairs: [], instructions }, rules: [], pairs: [], outdated: false }) as ModelDetail;

function setup(corrections: Partial<Correction>[] = []) {
  const store = { detail: signal<ModelDetail | null>(detail('No arrows.')), selected: signal({ id: 'm', name: 'M' }), selectedId: signal<string | null>('m'), draftName: signal<string | null>(null),
                  trainingSince: signal<number | null>(null), progress: signal(null), trainingError: signal(null), trained: signal(false), error: signal(null), loading: signal(false), models: signal([]), load: vi.fn(), train: vi.fn() };
  const api = { readInstructions: vi.fn(() => of({ understood: ['Do not change colours.'], ignored: ['Be nice.'], hint: 'I can act on …' })), corrections: vi.fn(() => of(corrections)), reviewCorrection: vi.fn(() => of({})) };
  TestBed.configureTestingModule({ providers: [provideRouter([]), { provide: ModelStore, useValue: store }, { provide: ApiService, useValue: api }] });
  const fixture = TestBed.createComponent(TrainPage);
  fixture.detectChanges();
  return { fixture, store, api, page: fixture.nativeElement as HTMLElement, component: fixture.componentInstance };
}

describe('TrainPage corrections', () => {
  it('offers the accepted PDFs of users for the next training of their model', () => {
    const { store, page, component } = setup([
      { id: 'a', model_id: 'm', status: 'approved', name: 'Accepted.pdf', author: 'Worker' },
      { id: 'b', model_id: 'm', status: 'submitted', name: 'Waiting.pdf', author: 'Worker' },
      { id: 'c', model_id: 'other', status: 'approved', name: 'Elsewhere.pdf', author: 'Worker' },
    ]);
    expect(page.textContent).toContain('Accepted.pdf');
    expect(page.textContent).toContain('Waiting.pdf');
    expect(page.textContent).not.toContain('Elsewhere.pdf');
    expect(component.canTrain()).toBe(true);
    component.train();
    expect(store.train).toHaveBeenCalledWith([], 'No arrows.', expect.any(Function));
  });
});

describe('TrainPage review', () => {
  it('lists what users sent, accepts it, and names what waits for another model', () => {
    const { api, page, component } = setup([
      { id: 'b', model_id: 'm', status: 'submitted', name: 'Waiting.pdf', author: 'Worker', note: 'Green title', edits: 0 },
      { id: 'd', model_id: 'other', model_name: 'Other', status: 'submitted', name: 'Elsewhere.pdf', author: 'Worker' },
    ]);
    expect(page.textContent).toContain('Green title');
    expect(page.textContent).toContain('Sent without corrections by Worker');
    expect(page.textContent).toContain('Also sent for training');
    expect(component.isRepeat()).toBe(true);
    [...page.querySelectorAll('button')].find((b) => b.textContent?.trim() === 'Accept')!.click();
    expect(api.reviewCorrection).toHaveBeenCalledWith('b', 'approve', '');
  });
});

describe('TrainPage instructions', () => {
  it('trains again with the same samples', () => {
    const { store, page } = setup();
    const button = page.querySelector<HTMLButtonElement>('.reactor')!;
    expect(button.disabled).toBe(false);
    expect(button.textContent).toContain('Train again');
    button.click();
    expect(store.train).toHaveBeenCalledWith([], 'No arrows.', expect.any(Function));
  });

  it('shows what the model has and uses changed ones at the next training', () => {
    const { fixture, store, page, component } = setup();
    expect(component.instructions()).toBe('No arrows.');
    component.addIdea('Do not change colours.');
    fixture.detectChanges();
    expect(page.textContent).toContain('Used at the next training');
    component.train();
    expect(store.train).toHaveBeenCalledWith([], 'No arrows. Do not change colours.', expect.any(Function));
  });

  it('tells what was understood and what has no effect', () => {
    vi.useFakeTimers();
    try {
      const { fixture, page, component } = setup();
      component.instructions.set('Do not change colours. Be nice.');
      fixture.detectChanges();
      vi.advanceTimersByTime(600);
      fixture.detectChanges();
      expect(page.querySelector('.understood')?.textContent).toContain('Do not change colours.');
      expect(page.querySelector('.understood')?.textContent).toContain('no effect: “Be nice.”');
    } finally {
      vi.useRealTimers();
    }
  });

  it('does not carry text over to another model', () => {
    const { fixture, store, component } = setup();
    component.instructions.set('Half written');
    store.detail.set(detail(''));
    store.selectedId.set('other');
    fixture.detectChanges();
    expect(component.instructions()).toBe('');
  });
});
