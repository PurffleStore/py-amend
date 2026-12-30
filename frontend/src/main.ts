import { bootstrapApplication } from '@angular/platform-browser';
import { appConfig } from './app/app.config';
import { App } from './app/app';
import { replaceOldAddress } from './app/core/old-address';

replaceOldAddress();
bootstrapApplication(App, appConfig)
  .catch((err) => console.error(err));
