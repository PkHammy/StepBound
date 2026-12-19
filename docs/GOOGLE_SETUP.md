# Connecting real step data (Google Health API)

The Fitbit Web API was shut down in November 2026. StepBound's "Fitbit" connection uses its
replacement, the Google Health API, with Google OAuth 2.0. The provider key in code stays `fitbit`.

## One-time Google Cloud setup

Follows Google's codelab "Make your first Google Health API call", with StepBound's redirect URI.

1. In the Google Cloud console, create a project and enable **Google Health API**
   (APIs & Services > Library).
2. Configure the consent screen (Google Auth Platform): app name, support email, **External**,
   contact email, accept the User Data Policy.
3. **Data Access**: add only the scope
   `https://www.googleapis.com/auth/googlehealth.activity_and_fitness.readonly`.
4. **Audience**: leave publishing status as *Testing* and add your Google account as a test user.
5. **Credentials > Create OAuth client > Web application**. Under Authorized redirect URIs add
   `http://localhost:8000/api/oauth/fitbit/callback`. Copy the client ID and secret.
6. Put them in `backend/.env`:
   ```
   FITBIT_CLIENT_ID=<client id>
   FITBIT_CLIENT_SECRET=<client secret>
   FITBIT_REDIRECT_URI=http://localhost:8000/api/oauth/fitbit/callback
   ```
7. Install the Google Health mobile app and sign in with the same account so there's data to read.

Then start the backend and frontend, sign in, open **Connect** and choose Fitbit.

To poke at the API by hand, use [google-health.http](google-health.http) with the VS Code REST Client
extension.

## Things to know

* **Testing-mode refresh tokens expire after 7 days** (`refresh_token_expires_in: 604799`). After
  that, sync returns 409 "please reconnect" and you connect again. Published apps don't have this
  limit.
* **No steps-only scope exists.** The scope above also allows exercise sessions, distance, calories
  and heart-rate-zone time. StepBound only calls the steps `dailyRollUp` endpoint. See
  [PRIVACY.md](PRIVACY.md).
* **Restricted scope.** Publishing to the public needs Google's OAuth verification and security
  review.
