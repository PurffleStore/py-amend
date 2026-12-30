# Putting Py-Amend online

Push the source to GitHub, connect it to Railway, enter the variables. Everything else happens by itself at every deployment:

| Done automatically | By |
|---|---|
| Install packages, build the interface, build the backend, start it | `Dockerfile` |
| Wait for the database, make or update its tables | the application, at the start (`backend/app/migrations`) |
| Make the folders for models and PDFs | the application, when they are needed |
| Make your administrator account | the application, at the first start, from `ADMIN_EMAIL` and `ADMIN_PASSWORD` |
| Provide the language model | part of the source (`backend/language_model`) |

## Which way

| | B. Everything on Railway (**recommended**) | A. Backend on Railway, interface at Hostinger |
|---|---|---|
| Repository | the whole project, one service | the whole project, the same service; the interface is also built and uploaded by hand |
| Interface | built and served by the backend service | static files at Hostinger |
| Database | PostgreSQL on Railway | PostgreSQL on Railway |
| Addresses | one, for example `app.example.com` | two: `app.example.com` and `api.example.com` |
| Extra settings | none | `FRONTEND_ORIGINS`, `PATTERN_HOSTS`, `config.js` |
| After a change of the interface | `git push` | `git push`, build and upload again |

B suits this application better: the sign-in cookie, the page pictures and the downloads all come from one address, and interface and backend are always the same version.
A works too and can be added later without changing the code. It needs two subdomains of **one domain**; with an address `….up.railway.app` for the backend, many browsers block the sign-in cookie.
In both cases Railway gets the whole repository. Do not set a root directory: the `Dockerfile` needs `backend` and `frontend`.

---

## 1. GitHub

From the project folder. `.gitignore` leaves out secrets, data, PDFs of customers, installed packages and everything that is built.

```powershell
git init -b main
```
```powershell
git add .
```
```powershell
git status --short | Select-String "\.env$|/data/|/web/|results/|\.db$"
```

The last command must print **nothing**. Then commit, and connect an empty **private** repository made on GitHub:

```powershell
git commit -m "Py-Amend, ready for deployment"
```
```powershell
git remote add origin https://github.com/YOUR-ACCOUNT/py-amend.git
```
```powershell
git push -u origin main
```

GitHub warns that `backend/language_model/model.safetensors` (87 MB) is larger than 50 MB. That is only a warning; the limit is 100 MB. Push with git: the upload page of the website stops at 25 MB.

## 2. Railway

1. **New Project → Deploy from GitHub repo**, and choose the repository. Railway finds the `Dockerfile`. The first deployment stops with “DATABASE_URL is missing”; that is expected until steps 2 to 4 are done.
2. **Create → Database → PostgreSQL**, in the same project.
3. Right-click the service of the application → **Attach volume**, mount path **`/data`**.
   This is the one thing that no file in the repository can do. It is the disk on which models and PDFs are kept; without it they would be gone after every deployment, so the application refuses to start.
4. Service → **Variables**:

   | Variable | Value | |
   |---|---|---|
   | `DATABASE_URL` | `${{Postgres.DATABASE_URL}}` (before the dot: the name of the database service) | needed |
   | `ADMIN_EMAIL`, `ADMIN_PASSWORD` | your own account, made at the first start; the password needs at least 10 characters. Delete `ADMIN_PASSWORD` afterwards | needed once |
   | `APP_COMPANY_NAME` | `Pykara` or `Majema`; without it `Pykara` | optional |
   | `ALLOW_PUBLIC_SIGNUP` | `true` when everybody on the internet may register a company; without it nobody can | optional |
   | `GUMROAD_PRODUCT_ID`, `GUMROAD_PRODUCT_URL` | for paid plans, see [PAYMENT.md](PAYMENT.md) | optional |
   | `PRO_PRICE_USD`, `PREMIUM_PRICE_USD`, `BILLING_ENFORCE` | without them `19`, `49` and `true` | optional |

   Do not set `PORT` or `PATTERN_DATA`. `backend/.env.example` explains every setting.
5. **Settings → Networking → Generate Domain**, then **Deploy**. `https://YOUR-ADDRESS/api/health` answers `{"status":"ok"}`, and you can sign in with your account.

Also worth setting, under **Settings**: healthcheck path `/api/health`, so that a version that does not work never replaces one that does. Leave **Replicas** at 1: training and counting rely on one process.
For a domain of your own, add it under Networking, make the CNAME record that Railway shows, and put the name in `PATTERN_HOSTS`, for example `app.example.com`; without that the answer is “Invalid host header”.

From then on every `git push` deploys. To change the tables later, add a file `0002_….sql` to `backend/app/migrations`; it is carried out once at the next start.

There is no `railway.json`: Railway stops reading that file on 1 January 2027 and does not accept it for new services.

## 3. Hostinger (only for way A)

1. Railway: give the service the domain `api.example.com` (end of part 2) and add the variables
   `PATTERN_HOSTS=api.example.com` and `FRONTEND_ORIGINS=https://app.example.com`.
2. Write the address of the backend in `frontend/hostinger/config.js`: `apiUrl: 'https://api.example.com'`.
3. Build:

   ```powershell
   Set-Location frontend; npm ci
   ```
   ```powershell
   npm run build:hostinger
   ```
4. hPanel → **File Manager** → the folder of `app.example.com` (`public_html`): upload the **contents** of `frontend/dist/hostinger`, with the hidden file `.htaccess`.
5. Switch on SSL for `app.example.com`. Without https nobody can sign in.

The addresses have no `#` (`/py-amend/train`). At Hostinger `.htaccess` makes them work: without that file, reloading a page or opening its link gives a 404. Old links with `#/` still open the right page.

**The current set-up: `https://pykara.ai/py-amend/`.** The Hostinger build is made for the folder `/py-amend/` (`baseHref` in `frontend/angular.json`). The browser only talks to `pykara.ai`: `frontend/hostinger/api.php` passes `/py-amend/api` on to Railway, whose address is `BACKEND` in that file. So there are no cross-site requests that a browser or an extension could block, and the sign-in cookie belongs to `pykara.ai`. `isRelayed: true` in `config.js` makes uploads travel as plain bytes, because PHP would unpack them. Upload the contents of `frontend/dist/hostinger` to `public_html/py-amend`. Never upload `backend/web`: that is the interface for Railway, and its `config.js` has no backend address. While the backend is at `….up.railway.app`, Railway needs `FRONTEND_ORIGINS=https://pykara.ai,https://www.pykara.ai` (without `/py-amend`) and `COOKIE_SAMESITE=none`. `SERVE_INTERFACE=false` keeps the Railway address from showing the interface too; the API goes on working.

Without `api.php` (steps 1 to 5 above), `config.js` has the complete address of the backend and no `isRelayed`. It can also be changed later at Hostinger, without building. When the interface has to be on another domain than the backend, set `COOKIE_SAMESITE=none`; Safari and others may still refuse to sign in.

## Another company name

Change `APP_COMPANY_NAME`, for example to `Majema`. Railway restarts the service, and name, logo and browser icon follow, also at Hostinger.
For a company other than Pykara and Majema, put its logo in `frontend/public`, add a line to `LOGOS` in `frontend/src/app/core/brand.store.ts` and deploy.
The name of the product is in `frontend/src/app/core/brand.ts`, `frontend/src/index.html` and `backend/app/settings.py`.

## Memory and time

- Measured on the development PC with your real files: training with 3 samples (113 MB) took 11 minutes, a 35-page PDF with instructions and a reference took 2 minutes (the longest single request 59 seconds). The server process used up to 920 MB of memory, with one training and one small job at the same time.
- Allow at least 2 GB of memory for the service, more when several people process PDFs at the same time. Railway's processors may be slower than the PC, so try one real training after the first deployment.
- Railway closes a request that is silent for 5 minutes. A training goes on at the server, and the page waits for its end. Do not deploy while somebody trains: that stops the training.
- An upload must be finished within 5 minutes. Three large samples (113 MB) need about 3 Mbit/s of upload speed.

## What is different on a server

- **Fonts.** Letters that a PDF does not contain are written in an installed font. Linux has no Arial, Calibri or Segoe UI. The image has free fonts with the same letter widths as Arial, Times New Roman, Courier New, Calibri and Cambria, and the result names every replaced font. Georgia, Verdana and Segoe UI become Times or Helvetica. If you have a licence for use on a server, put the `.ttf` files in the folder `fonts` of the volume and restart; then they are used.
- **Chat.** Usual requests work. Free wording and questions need Ollama, which is not in the image. It can run as a service of its own; set `PATTERN_AI_URL` to its private address.
- **Results page.** The list is kept in each browser for one web address, as before. At the new address it starts empty; accounts, models and PDFs are there after the move.
- **Backups.** Switch on backups for the volume and the database in Railway, both at the same time of day: they belong together.
- `python -m app.set_password name@example.com` for a forgotten password: open a shell with `railway ssh`.

## Only if you want the old accounts, models and PDFs online

A fresh deployment does not need this. The old data was moved out of the project, to the folder `py-amend-private-data` beside it; the commands below use that folder. Do it **before anybody signs up online and without `ADMIN_EMAIL`**: accounts are only copied into an empty database. Your developer account is among them.
Stop the application on this computer first.

**Accounts.** Database service → **Settings → Networking → Public Access**, then copy `DATABASE_PUBLIC_URL` from its variables:

```powershell
Set-Location backend; $env:DATABASE_URL = "PASTE DATABASE_PUBLIC_URL HERE"
```
```powershell
.\.venv\Scripts\python.exe -m app.migrate_to_postgres ..\..\py-amend-private-data\data\accounts.db
```
```powershell
Remove-Item Env:DATABASE_URL
```

It copies everything or nothing, compares every row, and only reads the SQLite file. Everybody keeps their password and signs in once more. Then switch Public Access off again.

**Files.** With the [Railway CLI](https://docs.railway.com/cli), from the folder `py-amend-private-data`, after `railway login` and `railway link`:

```powershell
railway volume files upload ./data/models /models
```
```powershell
railway volume files upload ./data/documents /documents
```
```powershell
railway volume files upload ./data/corrections /corrections
```

`railway volume files list /` must then show `models`, `documents` and `corrections` next to each other. The accounts and these files belong together, so take both or neither.
