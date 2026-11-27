# Deploy NirmaanNetra AI on Render (free)

You get a public HTTPS link like `https://nirmaannetra-xxxx.onrender.com` — phones can use camera & GPS on it.

## 1. Put the code on GitHub
1. Create a free account at https://github.com and click **New repository** → name `nirmaannetra` → **Private** → *Create* (don't add a README).
2. In a terminal inside the project folder (the one with `manage.py`):
   ```bash
   git init
   git add .
   git commit -m "NirmaanNetra AI"
   git branch -M main
   git remote add origin https://github.com/<your-username>/nirmaannetra.git
   git push -u origin main
   ```
   (`.gitignore` already leaves out the database, uploaded photos and generated models.)

## 2. Create the service on Render
1. Sign up at https://render.com with **"Sign in with GitHub"**.
2. Click **New → Blueprint**, choose the `nirmaannetra` repository (allow Render to access it if asked).
3. Render reads `render.yaml` and shows one **free** web service `nirmaannetra`. Click **Apply / Deploy Blueprint**.
4. Open the service → **Logs**. The first build takes about **5–10 minutes** (installs the AI libraries, then builds the demo).
   It is finished when you see `Done: 23 sites · … photo sets` and then `Your service is live 🎉`.

## 3. Use it
- Open the link shown at the top of the service page. Sign in with `ddo` / `demo1234` (all demo users are on the login page).
- Talati on a phone: open `https://<your-link>/field/` → sign in as `talati_gadhada` → **Allow location** and **camera**.
- Demo on a laptop far from Botad: `https://<your-link>/field/?demo=1` shows the demo-GPS switch.

## Good to know (free plan)
- **Sleeps after 15 minutes without visitors**; the next visit waits ~1 minute while it wakes. Open the link a minute before presenting.
- **Without Supabase, every restart returns to the fresh demo data** (the free plan has no permanent disk) — photos uploaded during a demo disappear when it sleeps or redeploys. To keep data, add Supabase (below).
- It runs on a small CPU share: checking a 3-photo set takes several seconds.
- **The demo passwords are public** (they are on the login page). Fine for judging; don't put real data on it.
- **Update the site:** `git add . && git commit -m "update" && git push` → Render rebuilds automatically.

## Optional: keep data permanently with Supabase (free)

Without this, the site uses a database file that resets to the demo on every restart. With Supabase, sites, users,
approvals **and photos** are kept. Photos stay private: the app shows them only to signed-in users.

**A. Create the Supabase project**
1. Sign up at https://supabase.com → **New project** → name `nirmaannetra`, choose a strong **database password** (save it),
   region **Mumbai (ap-south-1)** → *Create*.

**B. Database connection**
2. Click **Connect** (top of the project page) → choose **Session pooler** → copy the URI. It looks like
   `postgresql://postgres.abcdefgh:[YOUR-PASSWORD]@aws-0-ap-south-1.pooler.supabase.com:5432/postgres`
   Replace `[YOUR-PASSWORD]` with your database password.
   ⚠ Use **Session pooler**, not "Direct connection" — the direct one only works over IPv6, which Render can't reach.

**C. Photo storage**
3. **Storage** → **New bucket** → name `photos`, keep **Public** OFF → *Create*.
4. **Storage → S3 Configuration** (or Project Settings → Storage): make sure the S3 connection is enabled; copy the
   **Endpoint** (`https://<project-ref>.storage.supabase.co/storage/v1/s3`) and the **Region**.
5. Click **New access key** → copy the **Access key ID** and the **Secret access key** (the secret is shown only once).

**D. Tell Render**
6. Render → your service → **Environment** → add:

| Key | Value |
|---|---|
| `DATABASE_URL` | the Session pooler URI from step 2 (with your password) |
| `NN_S3_BUCKET` | `photos` |
| `NN_S3_ENDPOINT` | the endpoint from step 4 |
| `NN_S3_REGION` | the region from step 4 (e.g. `ap-south-1`) |
| `NN_S3_ACCESS_KEY` | access key ID from step 5 |
| `NN_S3_SECRET_KEY` | secret access key from step 5 |

7. **Save, rebuild and deploy**. The first build creates the demo in Supabase (takes longer than before because photos
   are uploaded). Every later deploy **keeps** the data — the log says `Database already has N sites — keeping the data`.

**Choices**
- Rebuild the demo from scratch: add `NN_RESEED=1`, deploy once, then **remove** it (otherwise every deploy resets).
- Real pilot without demo data: set `NN_SEED=none`, `NN_DDO_PASSWORD` and `NN_ADMIN_PASSWORD` before the first deploy →
  only the `ddo` and `admin` accounts are created; the DDO then adds TDOs, Talatis and sites.

**Free-plan limits:** 500 MB database and 1 GB of photos (≈ 3,000–5,000 photos). A Supabase project that has had no
activity for a week is **paused** — open the Supabase dashboard and click *Restore* (data is kept).

## If something goes wrong
| Problem | Fix |
|---|---|
| Build fails while creating the demo | Service → **Environment** → set `NN_DEMO_WORKS` to `10` → **Manual Deploy → Deploy latest commit** |
| "Bad Request (400)" on your own domain | Environment → add `NN_ALLOWED_HOSTS` = `your.domain.com` |
| Page has no styling | Check the build log shows `collectstatic` finished; redeploy |
| Phone doesn't ask for location | Use the `https://` link; tap 🔒 → Site settings → Location → Allow |
| Build log: "could not translate host name" / "Network is unreachable" for Supabase | You used the *Direct connection* string — use the **Session pooler** one |
| Build log: "password authentication failed" | Wrong password in `DATABASE_URL` (special characters like `@` or `#` must be URL-encoded, or choose a password without them) |
| Photos don't appear, log mentions `AccessDenied` / `NoSuchBucket` | Check the bucket name and the S3 keys/endpoint/region in Render → Environment |
| Site suddenly can't reach the database | The Supabase project was paused after a week without use → Supabase dashboard → *Restore* |

## Manual setup (instead of Blueprint)
New → **Web Service** → pick the repo → Runtime **Python 3**, Instance **Free**,
Build command `./build.sh`, Start command `gunicorn nirmaannetra.wsgi:application --workers 1 --threads 4 --timeout 120`,
Environment: `PYTHON_VERSION` = `3.12.8`, `NN_SECRET_KEY` = any long random text.
