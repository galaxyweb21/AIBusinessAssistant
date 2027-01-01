vosk-browser 0.0.8 (https://github.com/ccoreilly/vosk-browser), Apache License 2.0.
Kaldi/Vosk speech recognition compiled to WebAssembly. Vendored unmodified (dist/vosk.js) so that
offline speech works with no internet. The speech MODEL is not included: see docs/OFFLINE_SPEECH.md and
`python manage.py install_offline_speech`.

Local changes (only these): the inline base64 Web Worker was extracted verbatim to vosk-worker.js and
vosk.js now starts it with `new Worker(window.VOSK_WORKER_URL)`. The worker (Emscripten/embind) needs
eval and WebAssembly, so it is served with its own narrow Content-Security-Policy (see settings.py,
WHITENOISE_ADD_HEADERS_FUNCTION) and the page's policy stays strict.
