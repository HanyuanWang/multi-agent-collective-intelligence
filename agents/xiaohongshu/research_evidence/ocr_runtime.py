"""One process-local OCR engine; lock serializes initialization and inference."""
import threading,time
_engine=None
_lock=threading.Lock()
def recognize(path):
 global _engine
 with _lock:
  reused=_engine is not None
  initialization=0.0
  if _engine is None:
   from rapidocr_onnxruntime import RapidOCR
   started=time.monotonic();_engine=RapidOCR();initialization=time.monotonic()-started
  started=time.monotonic();raw,timing=_engine(str(path));inference=time.monotonic()-started
  return raw,timing,{'ocr_model_reused':reused,'ocr_initialization_seconds':initialization,'ocr_inference_seconds':inference}
