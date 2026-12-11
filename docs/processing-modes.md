# Offline and Online modes

| | Offline (default) | Online (opt-in) |
|---|---|---|
| Speech engine | Whisper on your Mac | Groq Whisper Large v3 or Large v3 Turbo |
| Setup | Download a speech model on first use | Save your own Groq Free-plan API key in Settings |
| Data sent | No recordings or vocabulary | Extracted audio, spoken language choice, and key terms, after confirmation |
| Long recordings | Limited by available disk, memory, and processing time | At most two hours per file, subject to your provider quota |

Use Offline for sensitive recordings. Use [the Groq console](https://console.groq.com/) to verify that the key belongs to a Free-plan account. Studio cannot verify your plan and will not subscribe, upgrade billing, retry automatically, or switch modes after a failure. Review [Groq's limits](https://console.groq.com/docs/rate-limits) and [data controls](https://console.groq.com/docs/your-data) before sending audio. The key stays in macOS Keychain and can be removed in Settings.

Online processes one short WAV part at a time without loading a local Whisper model. If the connection or quota interrupts the job, retry the same file with the same options to reuse completed parts. Studio retains the most recent interrupted job only, until another Online job starts with different settings, temporary files are cleared, the key changes, or the app closes. Cancelling prevents later parts; it cannot recall data already sent and an in-flight call may take time to finish.
