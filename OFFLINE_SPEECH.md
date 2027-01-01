# Offline voice control (no internet)

Chrome's built-in speech recognition is an internet service, so it cannot work offline. Voice control
therefore has three engines and picks the first that can work:

1. **Cloud** (Chrome/Edge default) when you are online. Most accurate.
2. **On-device** recogniser built into Chrome/Edge 139+, used when offline. The language pack is downloaded
   automatically, once, while you are online.
3. **Bundled engine** (Vosk, WebAssembly, runs entirely in the browser; works in any modern browser including
   Firefox). Used when offline and #2 is unavailable, or when the browser has no speech recognition at all.

If none can work, a typed command box (Alt+Shift+K) runs the same commands.

## One-time setup of the bundled engine (about 40 MB)

1. On a computer with internet, download a model from https://alphacephei.com/vosk/models,
   e.g. `vosk-model-small-en-us-0.15.zip` (small, fast). Larger models are more accurate but slower to load.
2. Copy the zip to the server and run:

   ```
   python manage.py install_offline_speech path/to/vosk-model-small-en-us-0.15.zip
   python manage.py collectstatic --noinput     # production only
   ```

   (`--check` shows whether a model is installed.) Restart the app. Voice control now says
   "Loading offline speech…" and "Offline speech ready" the first time it uses the engine.
3. Force it with the command "use offline speech"; return to the cloud with "use online speech".

## Things to know

- The microphone only works on `localhost` or HTTPS. Opening the app by an `http://192.168…` address on a
  LAN blocks the microphone in the browser; use HTTPS or run the browser on the server machine.
- The model loads into memory (a few seconds, roughly 150-300 MB for the small model) and reloads on each
  full page load; voice control resumes by itself.
- Accuracy offline is lower than the cloud service, especially for names and accents; commands, numbers and
  product names (including business nicknames) are the strong suit. Pronunciation tolerance applies as usual.
- Security: the page's Content-Security-Policy stays strict. Only the engine's worker file
  (`static/vendor/vosk/vosk-worker.js`) is served with its own policy that allows `eval` and WebAssembly,
  because the engine needs both; see `settings.py` (`WHITENOISE_ADD_HEADERS_FUNCTION`).
- Engine: vosk-browser 0.0.8 (Apache-2.0), vendored in `static/vendor/vosk/` (see its README for the two
  local changes). Models are separately licensed (the Vosk small models are Apache-2.0).
