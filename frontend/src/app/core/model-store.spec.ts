import { TestBed } from '@angular/core/testing';
import { Subject, of } from 'rxjs';

import { ApiError, ApiService } from './api.service';
import { ModelStore } from './model-store';
import { ModelDetail, ModelInfo, TrainingProgress, UserRole } from './models';
import { SessionStore } from './session.store';

const info = (id: string): ModelInfo => ({ id, name: id, created: '', pairs: [] });
const detail = (id: string) => ({ info: info(id), rules: [], pairs: [], outdated: false }) as ModelDetail;
const pair = { original: new File([], 'a.pdf'), processed: new File([], 'b.pdf') };

function setup(role: UserRole = 'admin') {
  localStorage.clear();
  const answer = new Subject<ModelDetail>();
  const api = { models: () => of([info('one'), info('two')]), model: (id: string) => of(detail(id)), createModel: vi.fn(() => answer), addPairs: vi.fn(() => answer), trainAgain: vi.fn(() => answer),
                trainingProgress: vi.fn(() => of<TrainingProgress>({ model: 'two', done: 1, total: 3, step: '' })) };
  TestBed.configureTestingModule({ providers: [{ provide: ApiService, useValue: api }] });
  TestBed.inject(SessionStore).set({ user: { id: 'u', full_name: 'A', email: 'a@b.test', role }, organisation: { id: 'o', name: 'O' }, model: null });
  const store = TestBed.inject(ModelStore);
  store.load();
  return { store, api, answer };
}

describe('ModelStore', () => {
  it('does not ask what a model learned for a user, who may not see it', () => {
    const { store } = setup('user');
    expect(store.selectedId()).toBe('one');
    expect(store.detail()).toBeNull();
    expect(store.error()).toBeNull();
  });

  it('opens the first model', () => expect(setup().store.detail()?.info.id).toBe('one'));

  it('creates a new model with its first training and opens it', () => {
    const { store, api, answer } = setup();
    const done = vi.fn();
    store.startDraft('Lesson');
    store.train([pair], 'No colours.', done);
    expect(store.trainingSince()).not.toBeNull();
    answer.next(detail('new'));
    expect(api.createModel).toHaveBeenCalledWith('Lesson', [pair], 'No colours.');
    expect(store.detail()?.info.id).toBe('new');
    expect(store.trained()).toBe(true);
    expect(done).toHaveBeenCalled();
  });

  it('learns again with other instructions without new samples', () => {
    const { store, api, answer } = setup();
    store.train([], 'Only marked areas.', () => undefined);
    answer.next(detail('one'));
    expect(api.trainAgain).toHaveBeenCalledWith('one', 'Only marked areas.');
    expect(store.trained()).toBe(true);
  });

  it('follows the progress of its own training only while it runs', () => {
    vi.useFakeTimers();
    try {
      const { store, api, answer } = setup();
      store.train([], '', () => undefined);
      vi.advanceTimersByTime(600);
      expect(store.progress()).toBeNull();
      api.trainingProgress.mockReturnValue(of({ model: 'one', done: 1, total: 3, step: 'Learning the patterns' }));
      vi.advanceTimersByTime(1000);
      expect(store.progress()?.done).toBe(1);
      answer.next(detail('one'));
      const asked = api.trainingProgress.mock.calls.length;
      vi.advanceTimersByTime(5000);
      expect(api.trainingProgress).toHaveBeenCalledTimes(asked);
    } finally {
      vi.useRealTimers();
    }
  });

  it('does not switch models when another one was opened during the training', () => {
    const { store, answer } = setup();
    store.train([pair], '', () => undefined);
    store.select('two');
    answer.next(detail('one'));
    expect(store.detail()?.info.id).toBe('two');
    expect(store.trainingSince()).toBeNull();
  });

  it('starts one training at a time and reports a failure', () => {
    const { store, api, answer } = setup();
    store.train([pair], '', () => undefined);
    store.train([pair], '', () => undefined);
    expect(api.addPairs).toHaveBeenCalledTimes(1);
    answer.error(new ApiError('This PDF is protected.', 400));
    expect(store.trainingError()).toBe('This PDF is protected.');
    expect(store.trainingSince()).toBeNull();
  });
});
