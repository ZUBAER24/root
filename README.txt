HEROKU PRIVATE WEB TERMINAL

1. Put app.py, requirements.txt, Procfile, runtime.txt and root_fixed.py
   in the root of your Heroku app repository.
2. In Heroku Dashboard > Settings > Config Vars, add:
   TERMINAL_PASSWORD = a long, unique password
   SECRET_KEY = a long, random secret string
3. Deploy the app.
4. Open https://YOUR-APP.herokuapp.com and log in.
5. Use the terminal to run your PRoot VPS Manager.

IMPORTANT:
- Never share your terminal password or SECRET_KEY.
- This is a password-protected remote shell. Anyone who gets access can run
  commands as the Heroku app user. Use it only on your own app.
- Heroku dyno files are temporary and can disappear on restart/redeploy.
  Do not rely on this for persistent VPS storage.
- Heroku is not a full VPS. PRoot, package installation, networking and
  long-running processes may be restricted by the platform.
- Keep xterm.js CDN access available in the browser.
\nTroubleshooting: This build fixes JS newline escaping and Heroku host validation, and logs WebSocket exceptions. If it disconnects, inspect Heroku Dashboard > More > View logs.\n