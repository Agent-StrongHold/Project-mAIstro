# Workspace interaction backlog

## Hands-free live conversation with the Workspace Agent

Status: Backlog · Provider undecided · Related: #1048, #1822

Keep typing and one-shot dictation. Add a distinct latching **Live** button beside the microphone in the persistent composer. One press starts a native speech-to-speech session; release does not end it. A second press ends the session. No separate voice screen, wake word, or chained STT → text model → TTS path.

Acceptance criteria:
- Off by default. Before capture, disclose provider, audio handling and usage; request microphone permission. Never persist live state across reloads.
- Show connecting, then a darker recessed button with inset shadow, pressed state, visible “Live · Listening” label and accessible toggle semantics. Distinguish listening, speaking, muted, reconnecting and stopped; do not rely on color alone.
- Allow natural interruption and repeated turns without pressing again. Keep a visible, keyboard-accessible stop control during playback and connection attempts. Stop releases all microphone tracks and closes the session.
- Use the same agent identity, conversation and authorized Project context as text. Preserve the edit, playhead and locked regions. Confirm scope changes before carrying a live session into another Project; stop on Workspace change, sign-out, permission loss or disconnect. No silent restart.
- Spoken tool requests follow the same approval and audit rules as typed ones. Voice never widens permissions. If unavailable, explain why and keep text usable; no silent fallback to dictation.
- Test: hands-free request for music, then transitions, interrupt a reply, stop, verify both tools remain and no more audio is captured. Cover denied permissions, network failure, scope changes and keyboard controls.
