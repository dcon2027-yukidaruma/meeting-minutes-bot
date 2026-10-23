from pathlib import Path

from .config import Settings
from .models import QualityError, Segment


class Transcriber:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.model = None

    def transcribe(self, path: Path) -> list[Segment]:
        if self.model is None:
            try:
                from faster_whisper import WhisperModel
            except ImportError:
                raise QualityError(
                    "Whisper未インストール。INSTALL_WHISPER=trueで再ビルドしてください"
                ) from None
            self.model = WhisperModel(
                self.settings.whisper_model,
                device=self.settings.whisper_device,
                compute_type=self.settings.whisper_compute_type,
                download_root=str(self.settings.data_dir / "models"),
            )
        raw, _ = self.model.transcribe(
            str(path), language="ja", vad_filter=True, word_timestamps=False
        )
        segments = []
        for i, segment in enumerate(raw):
            if segment.text.strip():
                segments.append(
                    Segment(
                        id=f"s{i:05}",
                        text=segment.text.strip(),
                        start=f"{segment.start:.2f}s",
                        end=f"{segment.end:.2f}s",
                    )
                )
        if not segments:
            raise QualityError("Whisperで発言を認識できませんでした")
        return segments
