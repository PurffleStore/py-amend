import { Routes } from '@angular/router';

import { PRODUCT_NAME } from './core/brand';
import { adminOnly, anyone, choosingModel, guestOnly, insideOnly, keepOpenChanges } from './core/guards';

const title = (page: string) => `${page} · ${PRODUCT_NAME}`;

export const routes: Routes = [
  { path: '', pathMatch: 'full', title: PRODUCT_NAME, canActivate: [anyone], loadComponent: () => import('./pages/home.page').then((m) => m.HomePage) },
  { path: 'login', title: title('Sign in'), canActivate: [guestOnly], loadComponent: () => import('./pages/sign-in.page').then((m) => m.SignInPage) },
  { path: 'signup', title: title('Sign up'), canActivate: [guestOnly], loadComponent: () => import('./pages/sign-up.page').then((m) => m.SignUpPage) },
  { path: 'choose-model', title: title('Choose a model'), canActivate: [choosingModel], loadComponent: () => import('./pages/choose-model.page').then((m) => m.ChooseModelPage) },
  { path: 'people', title: title('People'), canActivate: [adminOnly], loadComponent: () => import('./pages/people.page').then((m) => m.PeoplePage) },
  { path: 'plan', title: title('Plan'), canActivate: [adminOnly], loadComponent: () => import('./pages/plan.page').then((m) => m.PlanPage) },
  { path: 'train', title: title('Training'), canActivate: [adminOnly], loadComponent: () => import('./pages/train.page').then((m) => m.TrainPage) },
  { path: 'apply', title: title('Process a PDF'), canActivate: [insideOnly], canDeactivate: [keepOpenChanges], loadComponent: () => import('./pages/apply.page').then((m) => m.ApplyPage) },
  { path: 'results', title: title('Results'), canActivate: [insideOnly], loadComponent: () => import('./pages/results.page').then((m) => m.ResultsPage) },
  { path: 'corrections/:id', title: title('PDF sent for training'), canActivate: [insideOnly], loadComponent: () => import('./pages/corrections.page').then((m) => m.CorrectionsPage) },
  { path: '**', redirectTo: '' },
];
