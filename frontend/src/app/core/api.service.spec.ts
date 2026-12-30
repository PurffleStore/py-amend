import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { ApiError, ApiService } from './api.service';
import { apiBase } from './config';
import { ModelDetail } from './models';

const TRAIN = '/api/models/m1/train';
const GATEWAY_TIMEOUT = { status: 504, statusText: 'Gateway Timeout' };

function setup() {
  TestBed.configureTestingModule({ providers: [provideHttpClient(), provideHttpClientTesting()] });
  const http = TestBed.inject(HttpTestingController);
  const got: { detail?: ModelDetail; error?: ApiError } = {};
  TestBed.inject(ApiService).trainAgain('m1', '').subscribe({ next: (detail) => (got.detail = detail), error: (error) => (got.error = error) });
  const request = http.expectOne(TRAIN);
  const outcome = () => http.expectOne(`/api/training/${request.request.headers.get('Training-Key')}`);
  return { http, got, request, outcome };
}

describe('The address of the backend', () => {
  it('is this site when nothing is set', () => expect([apiBase(''), apiBase(undefined)]).toEqual(['/api', '/api']));
  it('is another server when set, with or without a slash', () =>
    expect([apiBase('https://api.example.com'), apiBase(' https://api.example.com/ ')]).toEqual(Array(2).fill('https://api.example.com/api')));
});

describe('Training over a connection that is cut', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it('sends the session along and takes the answer when it comes in time', () => {
    const { request, got } = setup();
    expect(request.request.withCredentials).toBe(true);
    request.flush({ info: { id: 'm1' } });
    expect(got.detail?.info.id).toBe('m1');
  });

  it('waits for the end and then shows the model', () => {
    const { http, request, got, outcome } = setup();
    request.flush('<html>timeout</html>', GATEWAY_TIMEOUT);
    vi.advanceTimersByTime(0);
    outcome().flush({ state: 'running' });
    vi.advanceTimersByTime(3000);
    outcome().flush({ state: 'done', model: 'm1' });
    http.expectOne('/api/models/m1').flush({ info: { id: 'm1' } });
    expect(got.detail?.info.id).toBe('m1');
    vi.advanceTimersByTime(10_000);
    http.verify();
  });

  it('shows why the training failed', () => {
    const { request, got, outcome } = setup();
    request.error(new ProgressEvent('error'));
    vi.advanceTimersByTime(0);
    outcome().flush({ state: 'failed', status: 422, message: 'Not a PDF.' });
    expect([got.error?.status, got.error?.message]).toEqual([422, 'Not a PDF.']);
  });

  it('reports the cut when the server does not know the training', () => {
    const { request, got, outcome } = setup();
    request.flush('', GATEWAY_TIMEOUT);
    vi.advanceTimersByTime(0);
    outcome().flush({ state: 'unknown' });
    expect(got.error?.status).toBe(504);
  });

  it('does not wait after a refusal of the application itself', () => {
    const { http, request, got } = setup();
    request.flush({ error: { code: 'plan_limit', message: 'Too many.' } }, { status: 402, statusText: 'Payment Required' });
    vi.advanceTimersByTime(10_000);
    http.verify();
    expect(got.error?.message).toBe('Too many.');
  });
});
