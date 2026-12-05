# Live Mic on macOS

1. Connect the microphone before opening Studio. In **Live Mic**, select it under **Audio Input**, choose the spoken language, and pick a model.
2. Select **Start Listening** and allow microphone access if macOS asks. The level indicator should move when you speak.
3. Use **Pause** when you don't want more speech captured. **Resume** uses the same session. **Stop** finishes the current phrase. **Clear** discards the captions shown for that session.
4. **Open in Editor** makes the captions an editable draft. **Save Project** keeps a named copy without replacing your file workspace.

Live transcribes the selected microphone input locally. This release does not translate captions or save microphone audio. File transcription and Live share the same inference slot; stop one before starting the other.

## If the microphone does not work

Check the selected device and look under **System Settings > Privacy & Security > Microphone**. Grant access only to the app or terminal you use to launch Studio, then reopen it if needed. If a level is visible but words take too long to appear, try **Tiny** or speak a short sentence followed by a pause.

The bundle smoke test checks startup and the microphone description, not whether an actual macOS permission prompt appeared. Use a short recording you control to confirm the installed app can capture speech.
