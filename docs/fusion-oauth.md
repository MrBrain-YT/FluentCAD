# Sign in to Fusion Team from FluentCAD

## Register a desktop app once

If your team already has a public APS desktop app configured for FluentCAD,
ask its owner for the **Client ID** and skip to sign-in.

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

## Sign in

In the **Fusion Team** window, paste the ID into **APS desktop app client ID**.
Select **Sign in with Autodesk**. Sign in with an account that has access to
the desired Fusion Team project and review the permissions in the browser.
When prompted, return to FluentCAD. The app can remember the public Client ID.
The access token stays in memory for the session. Sign in again when it expires.

FluentCAD uses the [APS authorization code flow with PKCE](https://aps.autodesk.com/en/docs/oauth/v2/tutorials/get-3-legged-token-pkce/)
and requests only `data:read`, `data:write` and `data:create` for
[Fusion Team file operations](https://aps.autodesk.com/en/docs/data/v2/tutorials/upload-file/).
The user's existing project permissions still apply.

## Troubleshooting

- **Callback mismatch.** Check the saved URL against **Desktop callback URL**
  in FluentCAD. Use `127.0.0.1` exactly. Open the browser on the same computer
  as FluentCAD. No public web server or port forwarding is required.
- **Local port unavailable.** Finish or cancel any other sign-in using port
  `43821` and retry. The listener accepts connections only on IPv4 loopback.
- **Sign-in timed out.** The browser has five minutes to return. Start a new
  sign-in and use the new tab. Each attempt has its own state and PKCE verifier.
  Keep the browser's callback URL with its query parameters private.
