import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { Injectable, inject, signal } from '@angular/core';
import { Observable, catchError, exhaustMap, filter, retry, switchMap, take, tap, throwError, timer } from 'rxjs';

import {
  AppInfo, Applied, Billing, Change, ChatReply, Correction, CorrectionDetail, CorrectionSide, DocumentInfo, InstructionsRead, ModelDetail, ModelInfo, ModelOption, NewPerson, NoticeList, PdfDocument, Person,
  Plan, PricePlan, Session, SignUpDetails, TrainingOutcome, TrainingProgress, Wishes,
} from './models';
import { API_BASE } from './config';
import { Pending } from './drafts';

const PLAN_LIMIT = 402;
/** Names a training, so that its end can be asked for when the connection was cut: some servers in between allow only a few minutes. */
const TRAINING_KEY = 'Training-Key';
const FOLLOW_MS = 3000;
const FOLLOW_RETRIES = 3;
/** Answers of a server in between, or none at all. */
const CUT_OFF = [0, 408, 502, 503, 504, 524];

export interface SamplePair { original: File; processed: File }
export type ToolOptions = Record<string, string | number | boolean>;
export interface Notes { notes: string[] }

export class ApiError extends Error {
  constructor(message: string, public readonly status: number) {
    super(message);
  }
}

function toApiError(error: HttpErrorResponse): Observable<never> {
  const body = error.error;
  const message = body?.error?.message ?? body?.detail?.[0]?.msg
    ?? (error.status === 0 ? 'Cannot reach the application. Is it still running in the terminal?' : `Request failed (${error.status})`);
  return throwError(() => new ApiError(message, error.status));
}

function isCutOff(error: HttpErrorResponse): boolean {
  return CUT_OFF.includes(error.status) && !error.error?.error?.code;
}

function newTrainingKey(): string {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) => byte.toString(16).padStart(2, '0')).join('');
}

function pairForm(pairs: SamplePair[], instructions: string): FormData {
  const form = new FormData();
  form.append('instructions', instructions);
  for (const pair of pairs) {
    form.append('originals', pair.original);
    form.append('processed', pair.processed);
  }
  return form;
}

/** The only place that knows the addresses and formats of the backend. */
@Injectable({ providedIn: 'root' })
export class ApiService {
  private readonly http = inject(HttpClient);

  /** Set when the plan of the company does not allow what was asked; the app shell shows it. */
  readonly planLimit = signal<string | null>(null);

  private send<T>(method: string, path: string, body?: unknown): Observable<T> {
    return this.answered(this.http.request<T>(method, `${API_BASE}${path}`, { body, withCredentials: true }));
  }

  private answered<T>(request: Observable<T>): Observable<T> {
    return request.pipe(catchError((e: HttpErrorResponse | ApiError) => (e instanceof ApiError ? throwError(() => e) : toApiError(e))),
      tap({ error: (e: ApiError) => { if (e.status === PLAN_LIMIT) this.planLimit.set(e.message); } }));
  }

  /** Training takes minutes. It goes on at the server when the connection is cut, so then its end is waited for. */
  private train(path: string, body: unknown): Observable<ModelDetail> {
    const key = newTrainingKey();
    const request = this.http.request<ModelDetail>('POST', `${API_BASE}${path}`, { body, withCredentials: true, headers: { [TRAINING_KEY]: key } });
    return this.answered(request.pipe(catchError((e: HttpErrorResponse) => (isCutOff(e) ? this.followTraining(key, e) : throwError(() => e)))));
  }

  private followTraining(key: string, cutOff: HttpErrorResponse): Observable<ModelDetail> {
    const ask = this.http.get<TrainingOutcome>(`${API_BASE}/training/${key}`, { withCredentials: true })
      .pipe(retry({ count: FOLLOW_RETRIES, delay: FOLLOW_MS }), catchError(() => throwError(() => cutOff)));
    return timer(0, FOLLOW_MS).pipe(
      exhaustMap(() => ask), filter((outcome) => outcome.state !== 'running'), take(1),
      switchMap((outcome) => {
        if (outcome.state === 'done') return this.model(outcome.model!);
        return throwError(() => (outcome.state === 'failed' ? new ApiError(outcome.message!, outcome.status!) : cutOff));
      }));
  }

  /** Whose name the application carries. */
  config() { return this.send<AppInfo>('GET', '/config'); }

  // Account
  me() { return this.send<Session>('GET', '/auth/me'); }
  signUp(details: SignUpDetails) { return this.send<Session>('POST', '/auth/signup', details); }
  signIn(email: string, password: string) { return this.send<Session>('POST', '/auth/login', { email, password }); }
  signOut() { return this.send<{ signed_out: boolean }>('POST', '/auth/logout'); }
  changePassword(current: string, next: string) {
    return this.send<{ signed_out: boolean }>('POST', '/auth/password', { current_password: current, new_password: next });
  }

  /** The models a user can choose from after signing in. */
  myModels() { return this.send<ModelOption[]>('GET', '/auth/models'); }
  chooseModel(id: string) { return this.send<Session>('POST', '/auth/model', { model_id: id }); }

  // Plan and payment
  plans() { return this.send<PricePlan[]>('GET', '/plans'); }
  billing() { return this.send<Billing>('GET', '/billing'); }
  activateLicense(key: string) { return this.send<Billing>('POST', '/billing/license', { license_key: key }); }
  checkLicense() { return this.send<Billing>('POST', '/billing/check'); }
  removeLicense() { return this.send<Billing>('DELETE', '/billing/license'); }

  // People and the models they may use (administrators)
  people() { return this.send<Person[]>('GET', '/people'); }
  addPerson(person: NewPerson) { return this.send<{ id: string }>('POST', '/people', person); }
  changePerson(id: string, change: { is_active?: boolean; password?: string }) { return this.send<{ changed: boolean }>('PATCH', `/people/${id}`, change); }
  deletePerson(id: string) { return this.send<{ deleted: boolean }>('DELETE', `/people/${id}`); }
  giveModel(personId: string, modelId: string) { return this.send<{ assigned: boolean }>('PUT', `/people/${personId}/models/${modelId}`); }
  withdrawModel(personId: string, modelId: string) { return this.send<{ withdrawn: boolean }>('DELETE', `/people/${personId}/models/${modelId}`); }

  // Corrected PDFs sent for training
  sendCorrection(documentId: string, note: string) { return this.send<CorrectionDetail>('POST', `/documents/${documentId}/correction`, { note }); }
  corrections() { return this.send<Correction[]>('GET', '/corrections'); }
  correction(id: string) { return this.send<CorrectionDetail>('GET', `/corrections/${id}`); }
  correctionChanges(id: string) { return this.send<Change[]>('GET', `/corrections/${id}/changes`); }
  reviewCorrection(id: string, decision: 'approve' | 'reject', note: string) { return this.send<CorrectionDetail>('POST', `/corrections/${id}/${decision}`, { note }); }
  correctionPageUrl(id: string, side: CorrectionSide, page: number): string { return `${API_BASE}/corrections/${id}/${side}/${page}.png`; }

  // Notifications
  notices() { return this.send<NoticeList>('GET', '/notices'); }
  markNoticesRead() { return this.send<{ read: boolean }>('POST', '/notices/read'); }

  // Models. Uploading samples also trains: the answer arrives when the training is finished.
  models() { return this.send<ModelInfo[]>('GET', '/models'); }
  model(id: string) { return this.send<ModelDetail>('GET', `/models/${id}`); }
  createModel(name: string, pairs: SamplePair[], instructions: string) {
    const form = pairForm(pairs, instructions);
    form.append('name', name);
    return this.train('/models', form);
  }
  addPairs(id: string, pairs: SamplePair[], instructions: string) { return this.train(`/models/${id}/pairs`, pairForm(pairs, instructions)); }
  /** Learns again from the samples the model already has. */
  trainingProgress() { return this.send<TrainingProgress>('GET', '/training'); }
  trainAgain(id: string, instructions: string) { return this.train(`/models/${id}/train`, { text: instructions }); }
  readInstructions(text: string) { return this.send<InstructionsRead>('POST', '/instructions', { text }); }
  deleteModel(id: string) { return this.send<{ deleted: boolean }>('DELETE', `/models/${id}`); }
  changeRule(modelId: string, ruleId: string, change: { enabled?: boolean; alternative?: number }) {
    return this.send<ModelDetail>('PATCH', `/models/${modelId}/rules/${ruleId}`, change);
  }
  pairPageUrl(modelId: string, pair: number, side: 'original' | 'processed', page: number): string {
    return `${API_BASE}/models/${modelId}/pairs/${pair}/${side}/${page}.png`;
  }

  // Documents
  upload(file: File) {
    const form = new FormData();
    form.append('file', file);
    return this.send<DocumentInfo>('POST', '/documents', form);
  }
  document(id: string) { return this.send<PdfDocument>('GET', `/documents/${id}`); }
  plan(documentId: string, modelId: string) { return this.send<Plan>('GET', `/documents/${documentId}/plan/${modelId}`); }
  apply(documentId: string, modelId: string, texts: Partial<Record<string, string>>, accepted: string[] = []) {
    return this.send<Applied>('POST', `/documents/${documentId}/apply/${modelId}`, { texts, accepted });
  }
  /** What is wanted for one PDF, in words and as markings in a reference PDF. Nothing is changed yet. Null when nothing was given. */
  readWishes(documentId: string, text: string, isOnly: boolean, reference: File | null) {
    const form = new FormData();
    form.append('text', text);
    form.append('only', String(isOnly));
    if (reference) form.append('reference', reference);
    return this.send<Wishes | null>('POST', `/documents/${documentId}/instructions`, form);
  }
  /** All changes in one step, which one undo takes back. A value of null removes the element, or the page. */
  applyChanges(documentId: string, { edits, additions }: Pending) {
    const files = additions.flatMap((a) => a.file ?? []);
    const form = new FormData();
    form.append('changes', JSON.stringify({
      edits: [...edits].map(([element, changes]) => ({ element, changes })),
      additions: additions.map(({ tool, page, box, options, file }) => ({ kind: tool.kind, page, file: file && files.indexOf(file),
        options: box ? { ...options, left: box[0], top: box[1], width: box[2] - box[0], height: box[3] - box[1] } : options })),
    }));
    files.forEach((file) => form.append('files', file));
    return this.send<Notes>('POST', `/documents/${documentId}/changes`, form);
  }
  chat(documentId: string, text: string, page: number, element: number | null) {
    return this.send<ChatReply>('POST', `/documents/${documentId}/chat`, { text, page, element });
  }
  undo(documentId: string) { return this.send<{ undone: boolean }>('POST', `/documents/${documentId}/undo`); }
  documentPageUrl(documentId: string, version: number, page: number): string {
    return `${API_BASE}/documents/${documentId}/v${version}/${page}.png`;
  }
  downloadUrl(documentId: string): string { return `${API_BASE}/documents/${documentId}/download`; }
}
