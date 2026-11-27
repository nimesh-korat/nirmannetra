# NirmaanNetra AI

**Geo-tagged photo-based AI verification & monitoring of rural development works**

Seva First Innovation Challenge 2026 · SSIP 2.0 Gujarat · Problem **PS000184** (Track A, IT/ITeS)
Department: District Development Office, Botad · Pilot: Botad, Barwala, Gadhada & Ranpur talukas
Team **TM003466** · Government Polytechnic, Ahmedabad

> Every rural work verified step by step with trusted photo evidence: captured offline, checked by AI, approved by officers.

---

## How it works

1. **DDO / TDO add a site** (map picker: site point, or start + end of a road/canal) and **assign it to a Talati**.
2. Every site follows the same **14-step sequence**. At each step the Talati uploads **one set of 3 photos — three sides of the site — together**:

   | Stage | Steps (each = 3 photos) |
   |---|---|
   | Excavation | Start → Middle → End → Close-up |
   | Foundation | Start → Middle → End → Close-up |
   | Concrete | Start → Middle → End → Close-up |
   | Completed | End → Close-up |

   For roads/canals, *Start* photos must be taken at the start point, *Middle* half-way and *End* at the end point. For a single-point site (pond, building) all photos are taken at the site.
3. **AI checks every photo**: distance to *that step's* target point, time, reuse (also against the other photos of the same set), quality, *is it a work site at all?*, stage, GPS pattern.
4. **TDO / DDO review the set**: **Approve all 3**, or **tick only the photo(s) to re-take** and write an **instruction (compulsory)**. The Talati re-takes only those; the good photos are kept.
5. **The next step unlocks only after approval.** After the last step the site closes automatically.
6. **Notifications** at every turn (bell icon for DDO/TDO, bell + phone notification in the field app).

## Roles

| User | Role | Opens on | Sees & can do |
|---|---|---|---|
| `ddo` | District Development Officer | Dashboard | **All talukas.** Adds/edits sites anywhere, assigns any Talati, creates & edits **TDOs, Talatis, Audit users**, reviews sets |
| `tdo_gadhada`, `tdo_botad`, `tdo_barwala`, `tdo_ranpur` | Taluka Development Officer | Dashboard | **Only their taluka.** Adds/edits sites & villages, **assigns sites to their Talatis**, creates & edits **their Talatis**, reviews sets |
| `talati_gadhada`, `talati_gadhada2` (two per taluka) | Talati-cum-Mantri | Field app | **Only the sites assigned to them.** Captures the sets; sees history, notifications and **their TDO's contact (call / WhatsApp)** |
| `audit` | Audit & vigilance | Dashboard | All talukas, read-only |
| `admin` | superuser | Dashboard | Everything + Django admin at `/admin/` |

All demo passwords: **`demo1234`**. DDO/TDO don't use the field app; Talatis can't open the dashboard.

## Quick start (laptop, ~3 minutes)

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python manage.py migrate
python manage.py seed_demo          # trains models + creates the Botad demo (≈ 2–3 min)
python manage.py runserver 0.0.0.0:8000
```

Open <http://localhost:8000>. Map tiles (OpenStreetMap / satellite) need internet on the viewing computer; everything else runs offline.

### Testing the field app on a real phone

Phones only allow **location and camera on HTTPS**. Run:

```bash
python manage.py runserver_https          # prints e.g.  https://192.168.1.23:8443/field/
```

Open that link on the phone (same Wi-Fi) → *Advanced → Proceed* (self-signed certificate) → sign in as a Talati → tap **📍 Allow location** and allow the camera. Make sure the phone's own GPS is on.

**Demo on a laptop far from Botad:** open `/field/?demo=1` — a "Demo: put GPS at the target point" switch appears. It is **never** shown or remembered otherwise, so real distances are never replaced by demo positions.

### Demo script for the judges (5–7 minutes)

1. **`tdo_gadhada`** → *Overview*: sets to review, re-takes outstanding, the **map** (where photos must be taken vs where they were taken), "review next".
2. *Review photos* → open an **AI-flagged** set: three sides side by side; the bad photo is pre-ticked with the reason (reused photo, 2 km away, blurry, a flower instead of the site, wrong stage…). Click *Ask to re-take* with no instruction → refused. Write one → sent.
3. Approve a clean set → "Next: …" — the Talati's next step unlocks.
4. *Map*: filter a Talati or a site; red dashed lines join photos taken outside the allowed radius to their target point.
5. *Sites & works* → **Add site**: paste coordinates from Google Maps (swapped lat/lng are fixed automatically), tick *Linear work* and click the end point; assign a Talati → the Talati and (for DDO-added sites) the TDO are notified.
6. *Talatis* → add / edit a Talati, reset a password, move sites to another Talati.
7. Review queue also shows a **laptop-screen photo** (in-app camera, right GPS — caught by the image AI), a **night photo** (21:30) and blurry / dark ones, each with its reason in English and Gujarati.
8. Phone or narrow window: **`talati_gadhada`** at `/field/?demo=1` → pick a site in 📷 *capture* state → the step card shows **Step 9/14 · Concrete · Start** and the distance to the target → take 3 photos → *Upload 3 photos together* → "Sent for approval". `talati_gadhada2` shows a **re-take request** with the TDO's instruction, the kept photos and the one to re-take. 👤 shows the **TDO's contact** with call / WhatsApp.
9. Sign out, press **Back**: you stay on the login page (no cached dashboard). Sign in and press **Back**: you stay signed in (no login form).

## What's in the prototype

| Synopsis component | Where | Status |
|---|---|---|
| Offline Gujarati / Hindi / English field app: step-by-step 3-photo sets, live camera only, GPS + time watermark, IndexedDB queue, auto-sync, history, notifications, TDO contact | `core/templates/core/field.html`, `core/static/field/` | ✅ |
| Django REST API, role-based access (DDO / TDO / Talati / Audit), strict scoping everywhere | `core/api.py`, `core/roles.py` | ✅ |
| Location check to the **step's target point** (site / start / middle / end), with GPS-accuracy gate | `verification/pipeline.py` | ✅ |
| Time · Reuse (SHA-256 + 256-bit pHash + ORB/ECC alignment) | `verification/checks.py` | ✅ |
| **Quality — trained detectors:** blur (motion, hand-shake, out-of-focus) and **photo of a laptop / phone / monitor screen** (MobileNetV2 features + pixel-grid moiré + colour fringing); too dark | `verification/quality.py`, `manage.py train_quality_models` | ✅ trained on real site photos |
| **Night:** sun position from the photo's GPS + capture time — photos after sunset / before sunrise are flagged even if night mode made them bright; the field app warns after sunset and marks dark / blurry shots instantly | `verification/quality.py`, field app | ✅ |
| **Is it a work site?** MobileNetV2 (ONNX, OpenCV) + trained head — rejects a printer / room / flower even at the right GPS | `verification/scene.py` | ✅ trained on real photos |
| Random Forest: stage (4 PS stages) and risk | `verification/ml.py` | ✅ synthetic bootstrap |
| K-Means: GPS pattern (road photos bunched at one end; one photo far from the rest) | `verification/ml.py` | ✅ |
| YOLO site objects | `verification/ml.py` | ⚙️ optional (`pip install ultralytics` + weights) |
| Review queue: approve set / re-take selected photos with compulsory instruction; 14-step progress per site | `core/views.py`, `review_*.html`, `work_detail.html` | ✅ |
| Map (Leaflet + OSM/satellite): target points & radius vs actual photo GPS | `core/static/core/map.js`, `/map/` | ✅ |
| Site form with map picker, explanations, coordinate validation (Botad bounds, swapped lat/lng) | `site_form.html` | ✅ |
| Notifications for DDO, TDO, Talati (bell, field-app badge, phone notification) | `core/notify.py` | ✅ |
| User management: DDO ↔ TDO/Talati/Audit, TDO ↔ own Talatis; edit, reset password, deactivate, move sites; *My profile* | `core/user_views.py` | ✅ |
| Append-only audit log; Pandas reports & CSV exports | `/audit/`, `/reports/` | ✅ |

## "Is it a work site?" model

MobileNetV2 (ImageNet, `ml_models/mobilenetv2-feat.onnx`, run by OpenCV, no GPU) gives 1,280 deep features; a logistic-regression head (`ml_models/site_head.npz`) gives a *site score*. Trained on 2,172 real photos (construction sites, concrete/road surfaces vs homes, people, animals, documents, products, ImageNet objects). Held-out accuracy **96.9 %**; all 19 never-seen devices (printer, monitor, phone, TV…) rejected. Retrain with pilot photos: `python manage.py train_site_model --download` or `--data <folder with site/ and not_site/> --from-db`.

## Quality detectors (blur, photo of a screen, night)

Trained by `python manage.py train_quality_models --data training_data` (uses the photos fetched by `train_site_model --download`).
Real site photos are re-blurred (motion 9–25 px, hand-shake, out-of-focus, soft) or re-photographed off a simulated display
(sub-pixel grid → moiré, perspective, glare, with or without the laptop frame). On 159 held-out real photos:

| | Caught | Genuine photos wrongly flagged |
|---|---|---|
| Blurry (motion / shake / out of focus) | 97–100 % | 0–2 % (very mild softness passes) |
| Photo of a screen (LCD stripes / phone OLED layouts) | 90–100 % (62 % when the screen itself is out of focus) | 0 % — incl. brick walls, fences, tiles, mesh |
| Night (sun > 4° below the horizon at the photo's GPS & time) | 100 % | 0 % in daylight |

A photo of the laptop / monitor itself (not a site picture on it) is rejected by the "is it a work site?" check.

## Distance — how it is measured

- Great-circle (haversine) distance from each photo's GPS fix to the **target point of its step**; for a road's *Close-up* step, to the nearest point on the road line.
- The field app shows the same number live ("9 m from the target point (Start) · ✓ right place") — but only once the GPS fix is better than ±50 m; before that it says "weak GPS — wait in the open", so a coarse first fix is never shown as a wrong distance.
- Sites are entered with a map picker; coordinates outside Botad district or with latitude/longitude swapped are refused with a clear message.

## Deploy free on Render

See **[DEPLOY_RENDER.md](DEPLOY_RENDER.md)** — GitHub → Render Blueprint, about 10 minutes, no server setup.
Optional: **Supabase** (free) for a permanent database and private photo storage — set `DATABASE_URL` and `NN_S3_*`.

## Pilot deployment

`docker compose up -d --build` → Django (gunicorn) + PostgreSQL. Then `docker compose exec web python manage.py createsuperuser`. Put it behind HTTPS (nginx / Caddy + Let's Encrypt). Change every `change-me` value first.

## Tests

```bash
python manage.py test core        # 46 tests: checks, sets & sequence, compulsory instruction, distance, roles, notifications, login/back, pages
```

## Honest limitations

- **Screen detector** is trained on simulated screen photos and real ImageNet device photos; test it with real phone photos of
  your laptop and retrain if needed. A very blurry photo of a screen (weak moiré) is caught less often — but is then usually
  flagged as blurry.
- **Night check** relies on the phone's clock; a manipulated clock is caught only partly (capture vs. upload time).

- **Stage model:** no labelled Botad photos yet — the stage Random Forest is bootstrapped on drawn scenes (`verification/synth.py`). Real-photo accuracy must be measured during the pilot; retrain with `train_models --from-db`.
- **Work-site model** learned mostly from building-construction photos; about 3 % of genuine rural-works photos may be flagged "not a site" (they go to the officer, not rejected). Retrain with pilot photos.
- **Phone notifications** appear while the app is open or in the background tab; true push when the phone is locked needs Web Push (VAPID keys) — planned for the pilot.
- **GPS spoofing apps** can fake coordinates; time, reuse, same-set duplicate and K-Means checks plus officer review mitigate it. Mock-location detection needs a native wrapper.
- Village names / coordinates in the demo are illustrative — replace with the DDO's works register.

## Project layout

```
nirmaannetra/          settings (SQLite prototype / PostgreSQL pilot), urls
core/                  models, sequence, REST API, dashboard & user views, notifications, roles, templates, field PWA
  management/commands  seed_demo · train_models · train_site_model · setup_models · runserver_https
  tests/               unit + integration + role tests
verification/          checks.py · scene.py · ml.py (RF, K-Means, YOLO) · pipeline.py · synth.py
ml_models/             MobileNetV2 (ONNX), site head; stage & risk RF are generated by seed_demo
docs/screenshots/      UI screenshots
```

Team: Nikunj Vaghela (lead, AI/ML) · Yug Rana (testing) · Divy Vaishnav (backend) · Dhruv Panchal (web app & UI) · Mentor: Hardik J. Prajapati, IT Dept., Government Polytechnic Ahmedabad.
