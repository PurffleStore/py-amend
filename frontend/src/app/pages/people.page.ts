import { DatePipe } from '@angular/common';
import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Observable } from 'rxjs';

import { ApiError, ApiService } from '../core/api.service';
import { ModelStore } from '../core/model-store';
import { ModelInfo, NewPerson, Person } from '../core/models';
import { MIN_PASSWORD_LENGTH } from '../core/passwords';
import { SessionStore } from '../core/session.store';
import { IconComponent } from '../shared/icon.component';
import { ModalComponent } from '../shared/modal.component';

/** The accounts of the company, and for each user the models they may work with. */
@Component({
  selector: 'app-people-page',
  imports: [DatePipe, FormsModule, IconComponent, ModalComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <header class="page-head"><h1>People</h1>
      <button class="btn primary" (click)="startAdding()"><app-icon name="plus" [size]="18" /> Add a person</button></header>
    @if (error()) { <div class="alert danger" role="alert">{{ error() }}</div> }
    @if (notice()) { <div class="alert ok" role="status">{{ notice() }}</div> }
    <div class="people">
      <div class="people-list" role="listbox" aria-label="People">
        @for (p of people(); track p.id) {
          <button class="person" role="option" [attr.aria-selected]="selectedId() === p.id" [class.active]="selectedId() === p.id" [class.off]="!p.is_active" (click)="select(p.id)">
            <span class="initials" aria-hidden="true">{{ initials(p.full_name) }}</span>
            <span class="min0"><strong class="ellipsis">{{ p.full_name }}</strong><small class="ellipsis">{{ p.email }}</small></span>
            <span class="muted small">{{ p.role !== 'user' ? 'Admin' : p.model_ids.length === 1 ? '1 model' : p.model_ids.length + ' models' }}</span>
          </button>
        }
      </div>

      @if (selected(); as p) {
        <section class="panel">
          <div class="panel-head">
            <div><h2>{{ p.full_name }} @if (p.is_owner) { <span class="badge">Owner</span> } @if (!p.is_active) { <span class="badge warn">Switched off</span> }</h2>
              <p class="muted small">{{ p.role !== 'user' ? 'Administrator' : 'User' }}. {{ p.last_login ? 'Last signed in ' + (p.last_login | date: 'd MMM y, HH:mm') : 'No sign-in recorded yet' }}.</p></div>
            @if (p.id !== session.user()?.id && !p.is_owner) {
              <div class="row gap wrap">
                <button class="btn ghost sm" (click)="startReset(p)"><app-icon name="key" [size]="17" /> Set new password</button>
                <button class="btn ghost sm" [class.danger-text]="p.is_active" (click)="setActive(p, !p.is_active)">{{ p.is_active ? 'Switch account off' : 'Switch account on' }}</button>
                <button class="btn ghost sm danger-text" (click)="remove(p)"><app-icon name="trash" [size]="17" /> Delete</button>
              </div>
            }
          </div>
          @if (p.role !== 'user') {
            <p class="muted">Administrators can use every model and need no assignment.</p>
          } @else {
            <h3>Models</h3>
            @for (m of assigned(); track m.id) {
              <div class="assigned"><app-icon name="layers" /><strong>{{ m.name }}</strong>
                <button class="btn ghost sm danger-text" (click)="withdraw(p, m)" [attr.aria-label]="'Remove access to ' + m.name"><app-icon name="trash" [size]="17" /> Remove</button></div>
            } @empty { <p class="muted">No model yet. {{ p.full_name }} can sign in but has no model to open.</p> }
            @if (free().length) {
              <form class="assign" (ngSubmit)="assign(p)">
                <label class="field">Give access to
                  <select name="model" [ngModel]="newModelId()" (ngModelChange)="newModelId.set($event)">
                    <option value="" disabled>Select a model</option>
                    @for (m of free(); track m.id) { <option [value]="m.id">{{ m.name }}</option> }
                  </select></label>
                <button class="btn" [disabled]="!newModelId() || busy()">Give access</button>
              </form>
            } @else if (!models.models().length && !models.loading()) { <p class="muted">There is no trained model to assign yet.</p> }
          }
        </section>
      } @else if (loading()) { <div class="skeleton tall"></div> }
      @else { <div class="empty"><strong>Select a person</strong><p class="muted">The models they can use appear here.</p></div> }
    </div>

    @if (isAdding()) {
      <app-modal heading="Add a person" (closed)="isAdding.set(false)">
        <form class="stack" (ngSubmit)="add()">
          <label class="field">Name<input name="name" [(ngModel)]="fullName" maxlength="120" required /></label>
          <label class="field">Email<input type="email" name="email" [(ngModel)]="email" maxlength="254" autocomplete="off" required /></label>
          <label class="field">First password<input type="password" name="password" [(ngModel)]="password" maxlength="200" autocomplete="new-password" required /></label>
          <p class="muted small">At least {{ minLength }} characters. Share this password with them directly. They can change it after signing in.</p>
          <label class="field">Role<select name="role" [(ngModel)]="role"><option value="user">User</option><option value="admin">Administrator</option></select></label>
          @if (formError()) { <div class="alert danger" role="alert">{{ formError() }}</div> }
          <button class="btn primary" [disabled]="!fullName.trim() || !email.trim() || password.length < minLength || busy()">Add person</button>
        </form>
      </app-modal>
    }
    @if (resetFor(); as p) {
      <app-modal [heading]="'New password for ' + p.full_name" (closed)="resetFor.set(null)">
        <form class="stack" (ngSubmit)="resetPassword(p)">
          <label class="field">New password<input type="password" name="password" [(ngModel)]="password" maxlength="200" autocomplete="new-password" required /></label>
          <p class="muted small">At least {{ minLength }} characters. This signs {{ p.full_name }} out everywhere.</p>
          @if (formError()) { <div class="alert danger" role="alert">{{ formError() }}</div> }
          <button class="btn primary" [disabled]="password.length < minLength || busy()">Set password</button>
        </form>
      </app-modal>
    }`,
  styles: `.assigned { display: flex; align-items: center; gap: var(--space-3); padding: 12px 0; border-top: 1px solid var(--border); } .assigned strong { flex: 1; overflow-wrap: anywhere; }`,
})
export class PeoplePage {
  readonly session = inject(SessionStore);
  readonly models = inject(ModelStore);
  private readonly api = inject(ApiService);
  readonly minLength = MIN_PASSWORD_LENGTH;
  readonly people = signal<Person[]>([]);
  readonly selectedId = signal<string | null>(null);
  readonly loading = signal(true);
  readonly busy = signal(false);
  readonly error = signal<string | null>(null);
  readonly notice = signal<string | null>(null);
  readonly formError = signal<string | null>(null);
  readonly isAdding = signal(false);
  readonly resetFor = signal<Person | null>(null);
  readonly newModelId = signal('');
  fullName = '';
  email = '';
  password = '';
  role: NewPerson['role'] = 'user';

  readonly selected = computed(() => this.people().find((p) => p.id === this.selectedId()) ?? null);
  readonly assigned = computed(() => this.models.models().filter((m) => this.selected()?.model_ids.includes(m.id)));
  readonly free = computed(() => this.models.models().filter((m) => !this.selected()?.model_ids.includes(m.id)));

  constructor() { this.load(); }

  private load(selectId?: string): void {
    this.api.people().subscribe({
      next: (people) => {
        this.people.set(people);
        this.loading.set(false);
        const wanted = selectId ?? this.selectedId();
        this.selectedId.set((people.find((p) => p.id === wanted) ?? people.find((p) => p.role === 'user') ?? people[0])?.id ?? null);
      },
      error: (e: ApiError) => { this.error.set(e.message); this.loading.set(false); },
    });
  }

  /** Sends a change, tells the result and shows the stored state again. */
  private run<T>(request: Observable<T>, done: string, failed = this.error, after: (answer: T) => string | void = () => undefined): void {
    this.busy.set(true);
    this.error.set(null);
    this.formError.set(null);
    this.notice.set(null);
    request.subscribe({
      next: (answer) => { this.busy.set(false); this.notice.set(done); this.load(after(answer) ?? undefined); },
      error: (e: ApiError) => { this.busy.set(false); failed.set(e.message); },
    });
  }

  initials(name: string): string { return name.split(/\s+/).filter(Boolean).slice(0, 2).map((part) => part[0].toUpperCase()).join(''); }

  select(id: string): void {
    this.selectedId.set(id);
    this.newModelId.set('');
    this.notice.set(null);
    this.error.set(null);
  }

  assign(p: Person): void {
    this.run(this.api.giveModel(p.id, this.newModelId()), `${p.full_name} can choose this model at the next sign-in.`);
    this.newModelId.set('');
  }

  withdraw(p: Person, m: ModelInfo): void {
    if (window.confirm(`Remove the access of ${p.full_name} to “${m.name}”? It ends at once. PDFs and corrections are kept.`)) {
      this.run(this.api.withdrawModel(p.id, m.id), `Access to “${m.name}” removed.`);
    }
  }

  setActive(p: Person, isActive: boolean): void {
    this.run(this.api.changePerson(p.id, { is_active: isActive }), isActive ? 'Account switched on.' : 'Account switched off and signed out.');
  }

  startReset(p: Person): void { this.password = ''; this.formError.set(null); this.resetFor.set(p); }

  resetPassword(p: Person): void {
    this.run(this.api.changePerson(p.id, { password: this.password }), 'New password set.', this.formError, () => { this.password = ''; this.resetFor.set(null); });
  }

  startAdding(): void {
    this.fullName = this.email = this.password = '';
    this.role = 'user';
    this.formError.set(null);
    this.isAdding.set(true);
  }

  add(): void {
    const next = this.role === 'user' ? ' Now give them a model.' : '';
    this.run(this.api.addPerson({ full_name: this.fullName, email: this.email, password: this.password, role: this.role }), `${this.fullName.trim()} was added.${next}`, this.formError,
             ({ id }) => { this.password = ''; this.isAdding.set(false); return id; });
  }

  remove(p: Person): void {
    if (window.confirm(`Delete the account of ${p.full_name}? They are signed out at once and cannot sign in again. Their PDFs and corrections are kept.`)) {
      this.run(this.api.deletePerson(p.id), `${p.full_name} was deleted.`);
    }
  }
}
