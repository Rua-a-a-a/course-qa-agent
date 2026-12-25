import os
from pathlib import Path
from functools import lru_cache
import numpy as np
from .config import ROOT, MODEL, MODEL_CACHE, DEVICE, DIMENSION, MAX_LENGTH, BATCH_SIZE

@lru_cache(maxsize=1)
def get_model():
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    os.environ["HF_DATASETS_OFFLINE"] = "1"
    import torch
    from FlagEmbedding import BGEM3FlagModel
    if not torch.cuda.is_available():
        raise RuntimeError("CUDA unavailable; check PyTorch GPU environment")
    override = os.environ.get("COURSE_QA_MODEL_PATH")
    candidates = [Path(override)] if override else [MODEL_CACHE / MODEL, MODEL_CACHE / "bge-m3", MODEL_CACHE]
    local = None
    for candidate in candidates:
        candidate = candidate if candidate.is_absolute() else ROOT / candidate
        if (candidate / "config.json").is_file():
            local = candidate.resolve()
            break
    if local is None and not override:
        from huggingface_hub import snapshot_download
        try:
            local = Path(snapshot_download(repo_id=MODEL, cache_dir=str(MODEL_CACHE), local_files_only=True))
        except Exception as exc:
            raise RuntimeError("本地 BGE-M3 缓存不存在，请配置 COURSE_QA_MODEL_PATH。") from exc
    if local is None:
        raise RuntimeError("COURSE_QA_MODEL_PATH 未指向本地 BGE-M3 模型目录。")
    return BGEM3FlagModel(str(local), use_fp16=True, devices=DEVICE, cache_dir=str(MODEL_CACHE))

def embed(texts):
    if not texts or any(not isinstance(t,str) or not t.strip() for t in texts):
        raise ValueError("texts must be nonempty strings")
    result = get_model().encode(texts, batch_size=BATCH_SIZE, max_length=MAX_LENGTH,
                                return_dense=True, return_sparse=False, return_colbert_vecs=False)
    vectors = np.asarray(result["dense_vecs"], dtype=np.float32)
    if vectors.shape != (len(texts), DIMENSION) or not np.isfinite(vectors).all():
        raise ValueError(f"Unexpected embedding shape/values: {vectors.shape}")
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    if (norms <= 0).any():
        raise ValueError("Zero embedding")
    return (vectors / norms).tolist()
