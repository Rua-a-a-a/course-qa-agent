"""Initialize a new isolated data directory, without overwriting an existing database."""
from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

from app.baseline_registration import BASELINE_ID, read_baseline, register_baseline
from app.config import ROOT, DATA, CORPUS, DB_DIR
from app.database import connect_db, get_database_status, get_db_path
from app.api.security import hash_password
from app.api.evaluation_manager import BASELINE_SHA256
from scripts.database.migrate_documents import migrate as migrate_v2
from scripts.database.migrate_quality import migrate as migrate_quality
from scripts.database.migrate_regression import migrate as migrate_regression

SCHEMA = ROOT / "deploy" / "seed_schema.sql"
EVAL_DATASET = ROOT / "evaluation" / "datasets" / "first_round_eval_v1_1.jsonl"
MARKER_NAME = ".docker_seed_complete"
EXTRA_TABLES = {"admin_eval_reviews", "admin_bad_cases", "admin_regression_samples"}


class SeedError(RuntimeError):
    """Fixed, safe initialization diagnostic."""


def _same_bytes(a: Path, b: Path) -> bool:
    return a.is_file() and hashlib.sha256(a.read_bytes()).digest() == hashlib.sha256(b.read_bytes()).digest()


def _copy_seed_file(source: Path, destination: Path) -> None:
    """Allow retry after interruption but never overwrite differing seed files."""
    if destination.exists():
        if not _same_bytes(source, destination):
            raise SeedError("容器内已存在不同的种子文件，已停止初始化。")
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as temporary:
        tmp = Path(temporary.name)
        with source.open("rb") as stream:
            shutil.copyfileobj(stream, temporary)
    try:
        if destination.exists():
            raise SeedError("种子文件发生并发修改。")
        tmp.replace(destination)
    finally:
        tmp.unlink(missing_ok=True)


def copy_seed_data(source_root: Path, target_root: Path) -> str:
    source = source_root / "chunks" / "textbook_ch1_3.jsonl"
    records, fingerprint = read_baseline(source, source_root)
    # Copy only the referenced images, not private uploads, databases or reports.
    for record in records:
        if record["chunk_type"] != "visual_asset":
            continue
        relative = Path(record["image_path"])
        if relative.is_absolute() or relative.parts[0] != "visual_assets" or ".." in relative.parts:
            raise SeedError("教材原图路径不符合种子数据规范。")
        original = source_root / relative
        if original.stat().st_size == 0:
            raise SeedError("教材原图为空，不能用占位图片初始化。")
        _copy_seed_file(original, target_root / relative)
    _copy_seed_file(source, target_root / "chunks" / source.name)
    _, copied_fingerprint = read_baseline(target_root / "chunks" / source.name, target_root)
    if copied_fingerprint != fingerprint:
        raise SeedError("种子语料复制后校验失败。")
    return fingerprint


def _password_hash(prompt: str) -> str:
    password = getpass.getpass(f"{prompt} 密码（8—128位）：")
    if password != getpass.getpass("再次输入密码："):
        raise SeedError("两次密码不一致。")
    if not 8 <= len(password) <= 128:
        raise SeedError("密码长度必须为8—128位。")
    return hash_password(password)


def create_seed_database(path: Path, schema: Path, password_hashes: dict, register) -> None:
    """Build an unpromoted temporary DB with all existing migrations."""
    if path.exists():
        raise SeedError("拒绝覆盖已有数据库。")
    conn = sqlite3.connect(path)
    try:
        conn.executescript(schema.read_text(encoding="utf-8-sig"))
        conn.commit()
    finally:
        conn.close()
    migrate_v2(path)
    migrate_quality(path)
    migrate_regression(path)
    result = register(path)
    if result.get("status") != "registered" or result.get("registered_chunks") != 208:
        raise SeedError("基准教材未完整注册。")
    conn = connect_db(path)
    try:
        from app.api.accounts import ensure_account_schema
        ensure_account_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        for username, role in (("student01", "student"), ("admin01", "admin")):
            conn.execute("INSERT INTO users(username, password_hash, role) VALUES (?, ?, ?)",
                         (username, password_hashes[username], role))
        if conn.execute("SELECT count(*) FROM chunks WHERE doc_id=?", (BASELINE_ID,)).fetchone()[0] != 208:
            raise SeedError("数据库教材记录数不符。")
        if conn.execute("PRAGMA foreign_key_check").fetchone():
            raise SeedError("数据库外键检查失败。")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def check_initialized(data_root: Path, db_path: Path) -> bool:
    if not (data_root / MARKER_NAME).is_file():
        return False
    if get_database_status(db_path)["status"] != "ready":
        raise SeedError("容器数据库状态异常，不自动覆盖。")
    conn = connect_db(db_path)
    try:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not EXTRA_TABLES <= tables:
            raise SeedError("容器数据库缺少评测管理表。")
    finally:
        conn.close()
    if not (data_root / "chroma" / "chroma.sqlite3").is_file():
        raise SeedError("容器向量索引文件缺失。")
    return True


def _guard_container() -> None:
    if (os.environ.get("COURSE_QA_DOCKER_SEED") != "1"
            or ROOT != Path("/app")
            or get_db_path() != DATA / "AIAgentDB.db"
            or not Path("/seed/chunks").is_dir()):
        raise SeedError("本脚本仅允许在本项目 Compose 容器的独立数据卷内运行。")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Only check initialized database and index.")
    parser.add_argument("--rebuild-incomplete-index", action="store_true",
                        help="Retry a failed initial index build, only before DB is created.")
    parser.add_argument("--local", action="store_true", help="Initialize a new local data directory explicitly.")
    args = parser.parse_args()
    try:
        if args.local:
            if os.environ.get("COURSE_QA_DOCKER_SEED") == "1" or get_db_path() != DATA / "AIAgentDB.db":
                raise SeedError("本地初始化必须使用当前工程默认数据目录。")
            seed = DATA
        else:
            _guard_container()
            seed = Path("/seed")
        database = get_db_path()
        if check_initialized(DATA, database):
            marker = json.loads((DATA / MARKER_NAME).read_text(encoding="utf-8"))
            if marker.get("chunks") != 356:
                raise SeedError("检测到旧初始化标记，请使用新的独立卷或保留旧工程。")
            conn = connect_db(database)
            try:
                if not {"is_active", "token_version"} <= {r[1] for r in conn.execute("PRAGMA table_info(users)")}:
                    raise SeedError("账号管理表结构不完整。")
            finally:
                conn.close()
            print("SEED READY: 356 textbook records initialized")
            return 0
        if args.check:
            raise SeedError("容器尚未初始化，请先运行 scripts.deployment.initialize。")
        if database.exists():
            raise SeedError("数据卷已有数据库但无初始化标记，拒绝覆盖，请检查数据卷。")
        if not sys.stdin.isatty():
            raise SeedError("初始化需要交互终端，用 docker compose run --rm backend 运行。")
        if hashlib.sha256(EVAL_DATASET.read_bytes()).hexdigest() != BASELINE_SHA256:
            raise SeedError("冻结评测集指纹不匹配。")
        DATA.mkdir(parents=True, exist_ok=True)
        lock = DATA / ".docker_seed_lock"
        try:
            lock.mkdir()
        except FileExistsError:
            raise SeedError("已有初始化任务或上次异常退出，请确认没有初始化进程后检查数据卷。") from None
        try:
            if database.exists() or (DATA / MARKER_NAME).exists():
                raise SeedError("初始化状态已改变，拒绝重复写入。")
            passwords = {name: _password_hash(name) for name in ("student01", "admin01")}
            from scripts.knowledge.export_vectors import validate_bundle, TRANSFER_NAME
            from app.config import MODEL, DIMENSION, MAX_LENGTH
            from scripts.deployment.sync_knowledge_base import synchronize
            bundle = json.loads((seed / "chunks" / TRANSFER_NAME).read_text(encoding="utf-8"))
            validate_bundle(seed, bundle, MODEL, DIMENSION, MAX_LENGTH)
            fingerprint = copy_seed_data(seed, DATA)
            print("Seed corpus: 208 chunks, 45 images; building isolated vector index.", flush=True)
            # Child exits before baseline registration takes a consistent Chroma snapshot.
            command = [sys.executable, "-m", "app.cli", "build"]
            if args.rebuild_incomplete_index:
                command.append("--rebuild")
            subprocess.run(command, cwd=ROOT, check=True)
            with tempfile.TemporaryDirectory(prefix=".seed-db-", dir=DATA) as tmp:
                working = Path(tmp) / "seed.db"
                create_seed_database(
                    working, SCHEMA, passwords,
                    lambda path: register_baseline(apply=True, db_path=path, corpus=CORPUS,
                                                   asset_root=DATA, db_dir=DB_DIR),
                )
                synchronize(seed, DATA, working, apply=True, backup_existing=False)
                # Preserve the verified corpus and vector bundle for reproducibility.
                for name in ("textbook_ch1_6.jsonl", TRANSFER_NAME):
                    _copy_seed_file(seed / "chunks" / name, DATA / "chunks" / name)
                # All DB connections are closed, current DB must not exist.
                if database.exists():
                    raise SeedError("目标数据库已存在，拒绝覆盖。")
                working.replace(database)
            (DATA / MARKER_NAME).write_text(json.dumps({"corpus_sha256": fingerprint, "chunks": 356},
                                                      ensure_ascii=False), encoding="utf-8")
            if not check_initialized(DATA, database):
                raise SeedError("初始化复核失败。")
            print("SEED READY: 356 chunks; student01 and admin01 created.")
        finally:
            lock.rmdir()
        return 0
    except SeedError as exc:
        print(f"DOCKER SEED FAILED: {exc}", file=sys.stderr)
        return 1
    except Exception:
        # The command does not print passwords or environment variables.
        # Known validation errors are safe, but child/SDK errors can contain details.
        print("DOCKER SEED FAILED: 请核对独立数据卷状态、教材文件、离线模型和 CUDA 环境，勿删除本机数据。", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
