from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
CORPUS = DATA / "chunks" / "textbook_ch1_3.jsonl"
MODEL_CACHE = ROOT / "models"
DB_DIR = DATA / "chroma"
COLLECTION = "software_engineering_bge_m3_v1"
MODEL = "BAAI/bge-m3"
DIMENSION = 1024
MAX_LENGTH = 1024
BATCH_SIZE = 8
DEVICE = "cuda:0"
