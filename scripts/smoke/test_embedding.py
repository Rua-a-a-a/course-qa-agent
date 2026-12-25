
import os
import time
import torch
import numpy as np
from pathlib import Path
from FlagEmbedding import BGEM3FlagModel

# 项目根目录
ROOT_DIR = Path(__file__).resolve().parents[2]

# 模型缓存目录
MODEL_DIR = ROOT_DIR / "models"
MODEL_DIR.mkdir(exist_ok=True)

# 1. 加载模型
print("正在加载 BGE-M3 模型...")
start_time = time.time()

model = BGEM3FlagModel(
    "BAAI/bge-m3",
    use_fp16=True,
    devices="cuda:0",
    cache_dir=str(MODEL_DIR)
)

print(f"模型加载耗时：{time.time() - start_time:.2f} 秒")

# 2. 准备测试文本
sentences = [
    "什么是软件危机？",
    "软件危机是软件开发和维护过程中遇到的一系列严重问题。",
    "Software crisis refers to problems in software development and maintenance.",
    "今天的天气很好。"
]

# 3. 生成文本向量
start_time = time.time()

result = model.encode(
    sentences,
    batch_size=4,
    max_length=512,
    return_dense=True,
    return_sparse=False,
    return_colbert_vecs=False
)

embeddings = result["dense_vecs"].astype(np.float32)

print(f"向量化耗时：{time.time() - start_time:.2f} 秒")
print("向量矩阵形状：", embeddings.shape)

# 4. 计算余弦相似度
norms = np.linalg.norm(embeddings, axis=1, keepdims=True)
normalized = embeddings / norms
similarities = normalized @ normalized.T

print("\n余弦相似度矩阵：")
print(np.round(similarities, 4))

# 5. 检查问题与其他文本的相似度
print("\n语义相似度测试：")

for i in range(1, len(sentences)):
    print(f"文本：{sentences[i]}")
    print(f"相似度：{similarities[0, i]:.4f}")

# 6. GPU 显存统计
print("\nGPU:", torch.cuda.get_device_name(0))
print(f"当前显存占用：{torch.cuda.memory_allocated() / 1024**3:.2f} GB")
print(f"峰值显存占用：{torch.cuda.max_memory_allocated() / 1024**3:.2f} GB")
