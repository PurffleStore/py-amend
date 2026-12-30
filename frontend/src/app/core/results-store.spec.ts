import { TestBed } from '@angular/core/testing';

import { ApiService } from './api.service';
import { Session } from './models';
import { ResultsStore } from './results-store';
import { SessionStore } from './session.store';

const session = (id: string, model: string | null = null): Session => ({ user: { id: 'u', email: 'a@acme.test', full_name: 'A', role: model ? 'user' : 'admin' }, organisation: { id, name: id }, model: model ? { id: model, name: model } : null });

describe('Results list', () => {
  beforeEach(() => localStorage.clear());

  it('is kept per company, and the earlier list goes to the first one', () => {
    localStorage.setItem('formera.results', JSON.stringify([{ id: 'old' }]));
    TestBed.configureTestingModule({ providers: [{ provide: ApiService, useValue: {} }] });
    const store = TestBed.inject(ResultsStore);
    const account = TestBed.inject(SessionStore);
    expect(store.results()).toEqual([]);
    account.set(session('one'));
    expect(store.results().map((r) => r.id)).toEqual(['old']);
    store.add({ id: 'new', name: 'n.pdf', notes: [], modelName: null, originalSizes: [], steps: null });
    account.set(session('two'));
    expect(store.results()).toEqual([]);
    account.set(session('one'));
    expect(store.results().map((r) => r.id)).toEqual(['new', 'old']);
  });

  it('is separate for every model a user works with, and from the administrator', () => {
    localStorage.setItem('formera.results', JSON.stringify([{ id: 'old' }]));
    TestBed.configureTestingModule({ providers: [{ provide: ApiService, useValue: {} }] });
    const store = TestBed.inject(ResultsStore);
    const account = TestBed.inject(SessionStore);
    account.set(session('one', 'savings'));
    expect(store.results()).toEqual([]);
    store.add({ id: 'mine', name: 'n.pdf', notes: [], modelName: 'savings', originalSizes: [], steps: [] });
    account.set(session('one', 'current'));
    expect(store.results()).toEqual([]);
    account.set(session('one'));
    expect(store.results().map((r) => r.id)).toEqual(['old']);
    account.set(session('one', 'savings'));
    expect(store.results().map((r) => r.id)).toEqual(['mine']);
  });
});
