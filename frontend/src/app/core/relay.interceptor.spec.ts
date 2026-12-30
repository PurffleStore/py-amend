import { HttpClient, provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { relayInterceptor } from './relay.interceptor';

function setUp(isRelayed: boolean) {
  window.APP_CONFIG = { isRelayed };
  TestBed.configureTestingModule({ providers: [provideHttpClient(withInterceptors([relayInterceptor])), provideHttpClientTesting()] });
  return { http: TestBed.inject(HttpClient), server: TestBed.inject(HttpTestingController) };
}

function form(): FormData {
  const upload = new FormData();
  upload.append('name', 'Lesson');
  return upload;
}

describe('relayInterceptor', () => {
  // The FormData of jsdom is unknown to the Response of Node. In a browser both belong together, so here both come from Node.
  beforeEach(async () => { vi.stubGlobal('FormData', (await new Response(new URLSearchParams()).formData()).constructor); });
  afterEach(() => { vi.unstubAllGlobals(); delete window.APP_CONFIG; });

  it('sends a form as plain bytes with its real type beside it', async () => {
    const { http, server } = setUp(true);
    http.post('/api/models', form()).subscribe();
    const sent = await vi.waitFor(() => server.expectOne('/api/models').request);
    expect(sent.headers.get('Content-Type')).toBe('application/octet-stream');
    expect(sent.headers.get('X-Body-Type')).toMatch(/^multipart\/form-data; ?boundary=/);
    expect(sent.body).toBeInstanceOf(Blob);
  });

  it('leaves forms alone without the relay', () => {
    const { http, server } = setUp(false);
    const upload = form();
    http.post('/api/models', upload).subscribe();
    expect(server.expectOne('/api/models').request.body).toBe(upload);
  });

  it('leaves everything else alone', () => {
    const { http, server } = setUp(true);
    http.post('/api/auth/login', { email: 'a' }).subscribe();
    expect(server.expectOne('/api/auth/login').request.headers.has('X-Body-Type')).toBe(false);
  });
});
