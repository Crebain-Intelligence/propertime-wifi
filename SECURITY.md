# Security

Report security concerns privately to the repository maintainers. Do not open a public issue containing credentials, browser data, screenshots, or employee attendance records.

## Local data

The app keeps its browser session, audit database, diagnostic screenshots, and logs under the current user's Library folder. These paths are intentionally excluded from Git.

The application never stores the Wi-Fi password or ProperTime password in its configuration. The automation retains the signed-in session in its dedicated browser profile, including a saved session-cookie file. Keep the entire profile private. **Open ProperTime** opens the configured reporting URL in the default browser, which uses its own sign-in.

