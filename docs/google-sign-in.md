# Google sign-in

"Continue with Google" appears on the sign-in and sign-up pages once the backend has a Google
OAuth client. Without one, the button stays hidden and email sign-up works as before.

## How it works

- The React app posts a form to `/api/allauth/browser/v1/auth/provider/redirect` (django-allauth,
  headless). allauth sends the browser to Google.
- Google sends the browser back to `/api/accounts/google/login/callback/`. allauth signs the person
  in and returns them to `/account/provider/callback` in the app, which goes on to Home.
- Google confirms the email address, so no verification email is sent. If an account with that
  email already exists, Google sign-in signs in to it.
- Only the `profile` and `email` scopes are asked for. No Google tokens are stored.

## Making the client (once, by the workspace owner)

Use [Manage OAuth Clients](https://support.google.com/cloud/answer/15549257) if the screens differ.

1. Open the Google Cloud console and pick (or create) a project for Syntropy.
2. Go to **Google Auth Platform**. If asked, fill in **Branding** (app name "Syntropy", your
   support email) and **Audience** (External). While the app is in Testing, add your own Google
   address as a test user.
3. Go to **Clients** and choose **Create client**. Application type: **Web application**.
4. Under **Authorized JavaScript origins** add `http://localhost:5173`.
5. Under **Authorized redirect URIs** add
   `http://localhost:8000/api/accounts/google/login/callback/`.
   (In development the Vite proxy forwards `/api` to Django on port 8000, so Google sees port
   8000.) When the app is hosted, add `https://<your domain>/api/accounts/google/login/callback/`
   too.
6. Create it. Copy the client ID and the client secret into `backend\.env`:

   ```
   GOOGLE_CLIENT_ID=...
   GOOGLE_CLIENT_SECRET=...
   ```

   Never paste the secret into chat or commit it.
7. Restart Django. The button appears on the sign-in page.

## Checking it

`GET /api/allauth/browser/v1/config` lists `google` under `socialaccount.providers` when the client
is set. The tests in `apps/accounts/tests/test_google.py` check the redirect to Google.
