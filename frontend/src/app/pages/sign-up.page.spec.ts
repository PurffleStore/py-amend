import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';
import { of, throwError } from 'rxjs';

import { ApiError, ApiService } from '../core/api.service';
import { Session } from '../core/models';
import { MIN_PASSWORD_LENGTH } from '../core/passwords';
import { SignUpPage } from './sign-up.page';

const OWNER: Session = { user: { id: 'u1', email: 'someone@acme.test', full_name: 'Someone', role: 'admin' }, organisation: { id: 'o1', name: 'Acme' }, model: null };
const GOOD_PASSWORD = 'x'.repeat(MIN_PASSWORD_LENGTH);

function open(answer: () => ReturnType<ApiService['signUp']>) {
  const signUp = vi.fn(answer);
  TestBed.configureTestingModule({ imports: [SignUpPage], providers: [provideRouter([]), { provide: ApiService, useValue: { signUp } }] });
  const navigate = vi.spyOn(TestBed.inject(Router), 'navigateByUrl').mockResolvedValue(true);
  const fixture = TestBed.createComponent(SignUpPage);
  fixture.detectChanges();
  return { page: fixture.componentInstance, signUp, navigate };
}

function fill(page: SignUpPage, password = GOOD_PASSWORD): void {
  page.companyName = 'Acme';
  page.fullName = 'Ada';
  page.email = 'ada@acme.test';
  page.password = password;
}

describe('Sign-up page', () => {
  it('creates the company and goes on to the training page', () => {
    const { page, signUp, navigate } = open(() => of(OWNER));
    fill(page);
    page.submit();
    expect(signUp).toHaveBeenCalledWith({ company_name: 'Acme', full_name: 'Ada', email: 'ada@acme.test', password: GOOD_PASSWORD });
    expect(navigate).toHaveBeenCalledWith('/train');
    expect(page.password).toBe('');
  });

  it('asks for every field and a long enough password before sending anything', () => {
    const { page, signUp } = open(() => of(OWNER));
    page.submit();
    expect(page.error()).toBe('Please fill in every field.');
    fill(page, 'short');
    page.submit();
    expect(page.error()).toContain(`${MIN_PASSWORD_LENGTH} characters`);
    fill(page);
    page.companyName = '   ';
    page.submit();
    expect(page.error()).toBe('Please fill in every field.');
    expect(signUp).not.toHaveBeenCalled();
  });

  it('shows why the server refused, for example a used e-mail address', () => {
    const { page, navigate } = open(() => throwError(() => new ApiError('An account with this e-mail address already exists.', 409)));
    fill(page);
    page.submit();
    expect(page.error()).toContain('already exists');
    expect(page.busy()).toBe(false);
    expect(navigate).not.toHaveBeenCalled();
  });
});
