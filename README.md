# Google Play verification service

This service is the trusted boundary for Play purchases. The Android client
never supplies a credit amount. Configure:

```text
FIREBASE_SERVICE_ACCOUNT_JSON=/secrets/firebase-admin.json
PLAY_SERVICE_ACCOUNT_JSON=/secrets/play-publisher.json
PLAY_PACKAGE_NAME=com.deep.lumoraai
PLAY_PRODUCT_CATALOG_JSON={"credits_starter":{"kind":"inapp","credits":50},"credits_creator":{"kind":"inapp","credits":150},"credits_studio":{"kind":"inapp","credits":500},"pro_monthly":{"kind":"subs","entitlement":"pro"},"pro_annual":{"kind":"subs","entitlement":"pro"},"elite_pro":{"kind":"subs","entitlement":"elite"}}
DATABASE_PATH=./billing.sqlite3
```

Run with `uvicorn app.main:app`. `POST /api/v1/billing/google-play/verify`
requires a Firebase ID token (`Authorization: Bearer <firebase-id-token>`) and accepts only
`product_id` and `purchase_token`. Google Play Developer API verification,
catalog mapping, and a unique purchase-token transaction provide idempotency.
The Android client acknowledges/consumes only after this endpoint returns
success. Subscription verification also requires the requested product ID to
match a Google `lineItems` entry and stores expiry/auto-renew state.
Deploy behind TLS and never expose service-account files. The endpoint is safe
to retry: one-time purchases are credited once per purchase token, while
subscription retries refresh expiry, auto-renew, and active/canceled state.
Run the included tests with `python -m pytest -q`. A production container is
provided in `backend/Dockerfile`; mount credentials read-only and inject the
three configuration values through your secret manager, not an image layer.

For a production deployment, put the service behind an authenticated TLS
reverse proxy, restrict the service account to the Play Android Publisher
permissions it needs, and back up `DATABASE_PATH` (or replace SQLite with a
transactional shared database before running multiple replicas).

## Firebase and tool-policy configuration

Keep Firebase/Auth/Firestore/Remote Config in the Firebase project and Vertex
AI in the separate Google Cloud project. Set `FIREBASE_PROJECT_ID` to the
Firebase project (`lumora-ai-58401` for this app) and provide either
`FIREBASE_CREDENTIALS_JSON` or `FIREBASE_SERVICE_ACCOUNT_JSON` as the Firebase
service-account JSON, or set `FIREBASE_CREDENTIALS_PATH` to its mounted file.
Each credential setting accepts JSON text or a file path.

The Firebase service account must be allowed to read Firestore and must have
the Firebase Remote Config Viewer role (`cloudconfig.configs.get`) for the
dynamic tool policy. If Remote Config is unavailable, the backend continues
serving the last valid cached policy and exposes safe diagnostics at
`GET /api/v1/tool-policy/status`.

The intended environment split is:

```text
FIREBASE_PROJECT_ID=your-firebase-project
FIREBASE_CREDENTIALS_JSON=<Firebase Admin service-account JSON>

GOOGLE_CLOUD_PROJECT=your-vertex-project
GOOGLE_APPLICATION_CREDENTIALS_JSON=<Vertex service-account JSON>
```

Do not put the Firebase JSON in `GOOGLE_APPLICATION_CREDENTIALS_JSON`, and do
not put the Vertex JSON in `FIREBASE_CREDENTIALS_JSON`.
