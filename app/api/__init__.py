"""Provider transport layer — ledger LOG-31.

Port of the Android app's ``api/`` package. Everything that speaks HTTP to a
model provider lives here, behind one error type (:mod:`app.api.errors`) so no
caller has to know which provider it was talking to in order to say something
useful to the learner.

``app/analysis/analysis_providers.py`` keeps the SDK-based post-session analysis
call it always had; this package is the REST surface Android grew afterwards —
key verification, model listing, Azure Speech, and the audio-grounded Gemini
calls the pronunciation work (LOG-04/LOG-05) needs.
"""
