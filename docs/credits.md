# Dependencies and model sources

Studio uses [Whisper](https://github.com/openai/whisper) speech models. The default engine is [Faster Whisper](https://github.com/SYSTRAN/faster-whisper), which runs the models through [CTranslate2](https://github.com/OpenNMT/CTranslate2) and downloads weights from [Systran on Hugging Face](https://huggingface.co/Systran). The optional Apple Silicon engine uses [MLX Whisper](https://github.com/ml-explore/mlx-examples/tree/main/whisper) and [MLX Community models](https://huggingface.co/mlx-community). These weights are downloaded separately, not bundled with Studio.

Optional Live translation uses [Argos Translate model packs](https://github.com/argosopentech/argospm-index) with CTranslate2 and [SentencePiece](https://github.com/google/sentencepiece). Online file transcription uses the [Groq speech API](https://console.groq.com/docs/speech-to-text).

[FFmpeg](https://ffmpeg.org/) handles media processing and microphone capture. [FastAPI](https://fastapi.tiangolo.com/) and [Uvicorn](https://www.uvicorn.org/) run the local server. [pywebview](https://pywebview.flowrl.com/) provides the desktop window, and [python-docx](https://python-docx.readthedocs.io/) and [ReportLab](https://www.reportlab.com/) generate document exports.

See [requirements.txt](../requirements.txt) for the application dependencies. For redistribution, check the upstream terms for the specific dependencies and model weights you intend to ship.
