"""Распознавание голосовых локально (faster-whisper, бесплатно, без интернета после загрузки модели)."""
import asyncio
import io
import logging
import os

log = logging.getLogger("voice")
_model = None
MODEL_SIZE = os.getenv("WHISPER_MODEL", "small")  # tiny / base / small / medium


def _load():
    global _model
    if _model is None:
        from faster_whisper import WhisperModel
        from config import DATA
        _model = WhisperModel(MODEL_SIZE, device="cpu", compute_type="int8", download_root=str(DATA / "whisper"))
    return _model


def model_ready():
    return _model is not None


def _transcribe(data: bytes) -> str:
    segments, _ = _load().transcribe(io.BytesIO(data), language="ru", beam_size=1, vad_filter=True,
                                     initial_prompt="Фольксваген Гольф, Шкода Октавия, дизель, автомат, 2015 год, "
                                                    "до 40 тысяч злотых, пробег до 200 тысяч, TDI, TSI.")
    return " ".join(s.text.strip() for s in segments).strip()


async def transcribe(data: bytes) -> str:
    return await asyncio.get_running_loop().run_in_executor(None, _transcribe, data)
