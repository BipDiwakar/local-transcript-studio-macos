# Local data and storage

Studio performs transcription on the Mac; it does not send recordings to a transcription service. Installing dependencies and downloading a model require internet. This release has no cloud transcription mode.

| What | Where | How to manage it |
|---|---|---|
| Current draft | Studio's Application Support folder | **Tools > Discard Draft** clears the draft, not saved projects. |
| Saved projects | Projects folder in Application Support | Open **Projects** to rename, reopen, or delete a named copy. |
| Preferences and vocabulary | Studio's Application Support folder | Open **Settings** or **Vocabulary** to update them. |
| Exported documents | Local Transcript Studio Exports in Downloads | Use **Open Exports Folder** or **Show in Finder**. These copies are independent of Studio. |
| Uploaded audio and video | Temporary files for the running process | **Clear Temp & Unload Model** clears registered uploads and their previews when idle. It doesn't delete the originals, projects, or exports. |
| Model files | Hugging Face model cache | Review downloaded models in **Settings** before removing one. The cache may be shared with other apps. |
| Python runtime | Studio's Application Support folder | Setup keeps versioned runtimes outside the app bundle. Removing a runtime can prevent a build from opening. |

Use **Settings > Open App Data** to find the support folder. Model files normally live in the Hugging Face cache in your home directory; environment settings such as `HF_HOME` and `HF_HUB_CACHE` can change it. See [Hugging Face cache configuration](https://huggingface.co/docs/huggingface_hub/package_reference/environment_variables).

Local files remain available to anyone who can access your Mac account or its backups. The local server is intended for loopback use only. Don't bind it to a network interface or give an untrusted app access to it.
