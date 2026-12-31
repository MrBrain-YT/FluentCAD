# Sign in to Fusion Team from FluentCAD

FluentCAD includes a public Autodesk desktop app registration. Go straight to
[Sign in](#sign-in) to use your own Autodesk account.

## Register a different desktop app for a custom build

1. Sign in to [Autodesk Platform Services](https://aps.autodesk.com/) and open
   **My applications**. Select your APS developer hub. If you need a hub,
   follow Autodesk's [app registration guide](https://aps.autodesk.com/en/docs/oauth/v2/tutorials/create-app/).
2. Select **Create application**, name the app and choose **Desktop, Mobile,
   Single-Page App**. This is a public client.
3. In the app settings, enable **Data Management API** under **API Access**.
   Enter this exact **Callback URL**, including the port and without a trailing slash.

   ```text
   http://127.0.0.1:43821/oauth/callback
   ```

4. Select **Save changes**. Copy the **Client ID** from the app settings.
   FluentCAD never needs a client secret.
5. Set `APS_CLIENT_ID` in [fusion_session.py](../app/UI/model/fusion_session.py) for distribution.
   To test a registration without rebuilding, set the `FLUENTCAD_APS_CLIENT_ID` environment
   variable before starting FluentCAD. It takes precedence over the bundled value.
   Earlier installations can still use a public ID from `fusion_team/client_id` when neither is set.
   Without a configured ID the sign-in button stays disabled.

## Sign in

In the **Projects** sidebar, choose **Source → Fusion Team**, then select **Sign in with Autodesk**. Sign in with an account that has access to
the desired Fusion Team project and review the permissions in the browser.
When prompted, return to FluentCAD. After a restart, open Fusion Team online to resume the session.
FluentCAD only opens the browser for interactive sign-in.

On Windows the access token stays in memory. The refresh token is protected with
[user-scoped DPAPI](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata)
and stored per app in `%LOCALAPPDATA%\FluentCAD\FusionTeam`. FluentCAD saves each rotated
refresh token before fetching projects. If secure storage is unavailable or Autodesk
does not issue a refresh token, the sidebar reports that sign-in is temporary.
**Sign out** removes the local saved sign-in. Browser cookies are managed by Autodesk.

FluentCAD uses the [APS authorization code flow with PKCE](https://aps.autodesk.com/en/docs/oauth/v2/tutorials/get-3-legged-token-pkce/)
and requests only `data:read`, `data:write` and `data:create` for
[Fusion Team file operations](https://aps.autodesk.com/en/docs/data/v2/tutorials/upload-file/).
The user's existing project permissions still apply.

## Troubleshooting

- **Callback mismatch.** Check the saved URL against the address in step 3.
  Use `127.0.0.1` exactly. Open the browser on the same computer
  as FluentCAD. No public web server or port forwarding is required.
- **Local port unavailable.** Finish or cancel any other sign-in using port
  `43821` and retry. The listener accepts connections only on IPv4 loopback.
- **Sign-in timed out.** The browser has five minutes to return. Start a new
  sign-in and use the new tab. Each attempt has its own state and PKCE verifier.
  Keep the browser's callback URL with its query parameters private.
