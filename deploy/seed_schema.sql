-- AIAgentDB V1.1 full schema dump.
-- Application connections must explicitly enable PRAGMA foreign_keys=ON.
PRAGMA foreign_keys=ON;
BEGIN TRANSACTION;
CREATE TABLE bad_cases (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,                 -- 主键
    trace_id   TEXT NOT NULL,                                     -- 关联失败轨迹，关联 traces.id
    marked_by  INTEGER,                                           -- 标记人，关联 users.id
    reason     TEXT,                                              -- 标记原因
    resolved   INTEGER NOT NULL DEFAULT 0,                        -- 是否已处理，0/1
    created_at TEXT NOT NULL DEFAULT (datetime('now')), resolution_note TEXT, resolved_by INTEGER
    REFERENCES users(id) ON DELETE SET NULL, resolved_at TEXT,           -- 创建时间
    FOREIGN KEY (trace_id) REFERENCES traces(id) ON DELETE CASCADE,
    FOREIGN KEY (marked_by) REFERENCES users(id)
);
CREATE TABLE chunks (
    id          TEXT PRIMARY KEY,                                 -- 分块 ID，建议 doc_id::chunk_idx
    doc_id      TEXT NOT NULL,                                    -- 所属文档，关联 documents.id
    chunk_idx   INTEGER NOT NULL,                                 -- 文档内分块序号
    content     TEXT NOT NULL,                                    -- 分块文本内容
    source_file TEXT NOT NULL,                                    -- 来源文件名（冗余，检索直接返回）
    course      TEXT NOT NULL,                                    -- 所属课程
    chapter     TEXT NOT NULL,                                    -- 所属章节
    status      TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','deleted')), -- active 有效 / deleted 逻辑删除
    created_at  TEXT NOT NULL DEFAULT (datetime('now')), chunk_type TEXT
    CHECK (chunk_type IS NULL OR chunk_type IN ('body_text','visual_asset')), chapter_no INTEGER
    CHECK (chapter_no IS NULL OR chapter_no > 0), chapter_title TEXT, section_id TEXT, section_title TEXT, printed_page_start INTEGER
    CHECK (printed_page_start IS NULL OR printed_page_start > 0), printed_page_end INTEGER
    CHECK (printed_page_end IS NULL OR printed_page_end > 0), printed_pages_json TEXT, pdf_file_page_indices_json TEXT, source_page_ids_json TEXT, source_title TEXT, source_author TEXT, source_pdf_sha256 TEXT, content_hash TEXT, contains_formula INTEGER NOT NULL DEFAULT 0
    CHECK (contains_formula IN (0,1)), rag_ready INTEGER NOT NULL DEFAULT 0
    CHECK (rag_ready IN (0,1)), review_status TEXT NOT NULL DEFAULT 'legacy'
    CHECK (review_status IN ('draft','pending_review','accepted','rejected','legacy')), asset_id TEXT, asset_type TEXT, asset_no TEXT, image_path TEXT, label TEXT, metadata_json TEXT, vector_status TEXT NOT NULL DEFAULT 'pending'
    CHECK (vector_status IN ('pending','indexed','failed','delete_pending','deleted')), vector_error TEXT, indexed_at TEXT,          -- 创建时间
    FOREIGN KEY (doc_id) REFERENCES documents(id) ON DELETE CASCADE,
    UNIQUE (doc_id, chunk_idx)
);
CREATE TABLE course_info (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,                -- 主键
    course_name TEXT NOT NULL,                                    -- 课程名称，如“软件工程”
    info_type   TEXT NOT NULL CHECK (info_type IN ('deadline','schedule','contact')), -- 信息类型：截止时间/安排/联系方式
    content     TEXT NOT NULL,                                    -- 具体内容
    updated_at  TEXT NOT NULL DEFAULT (datetime('now')),          -- 更新时间
    UNIQUE (course_name, info_type)                               -- 同一课程同一类型唯一
);
CREATE TABLE documents (
    id          TEXT PRIMARY KEY,                                 -- 文档 UUID
    filename    TEXT NOT NULL,                                    -- 原始文件名
    file_type   TEXT NOT NULL CHECK (file_type IN ('pdf','md','txt')), -- 文件类型
    file_path   TEXT NOT NULL,                                    -- uploads/ 下存储路径
    course      TEXT NOT NULL DEFAULT '软件工程',                  -- 所属课程
    chapter     TEXT NOT NULL DEFAULT '未分类',                    -- 所属章节
    status      TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','deleted')), -- active 有效 / deleted 逻辑删除
    uploaded_by INTEGER,                                          -- 上传者，关联 users.id
    created_at  TEXT NOT NULL DEFAULT (datetime('now')),          -- 创建时间
    updated_at  TEXT NOT NULL DEFAULT (datetime('now')), processing_status TEXT NOT NULL DEFAULT 'pending'
    CHECK (processing_status IN ('pending','processing','indexed','failed','deleting','deleted')), processing_error TEXT, file_size_bytes INTEGER
    CHECK (file_size_bytes IS NULL OR file_size_bytes >= 0), file_sha256 TEXT, processed_at TEXT, index_collection TEXT, index_model TEXT,          -- 更新时间
    FOREIGN KEY (uploaded_by) REFERENCES users(id)
);
CREATE TABLE eval_cases (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,       -- 评测样本主键
    question             TEXT NOT NULL,                           -- 问题
    expected_points_json TEXT NOT NULL,                           -- 标准答案要点数组 JSON
    expected_sources_json TEXT,                                   -- 期望引用来源文件数组 JSON
    should_call_tools    INTEGER NOT NULL DEFAULT 1 CHECK (should_call_tools IN (0,1)), -- 是否应调用工具
    expected_tools_json  TEXT,                                    -- 期望调用的工具名数组 JSON（可选）
    source               TEXT NOT NULL DEFAULT 'manual' CHECK (source IN ('manual','badcase')), -- 来源：人工/ Bad Case 回流
    active               INTEGER NOT NULL DEFAULT 1,              -- 是否启用，1 启用
    created_at           TEXT NOT NULL DEFAULT (datetime('now'))  -- 创建时间
);
CREATE TABLE eval_results (
    id                     INTEGER PRIMARY KEY AUTOINCREMENT,     -- 明细主键
    run_id                 TEXT NOT NULL,                         -- 所属评测运行，关联 eval_runs.id
    case_id                INTEGER NOT NULL,                      -- 评测样本，关联 eval_cases.id
    trace_id               TEXT,                                  -- 关联的 Agent 运行轨迹
    answer                 TEXT,                                  -- 模型回答
    retrieved_sources_json TEXT,                                  -- 实际检索到的来源 JSON
    called_tools_json      TEXT,                                  -- 实际调用的工具 JSON
    retrieval_hit          INTEGER,                               -- 检索是否命中，0/1
    point_coverage         REAL,                                  -- 要点覆盖率
    citation_correct       INTEGER,                               -- 引用是否正确，0/1
    tool_success           INTEGER,                               -- 工具调用是否成功，0/1
    latency_ms             INTEGER,                               -- 单条耗时
    created_at             TEXT NOT NULL DEFAULT (datetime('now')), manual_verdict TEXT
    CHECK (manual_verdict IS NULL OR manual_verdict IN ('PASS','PARTIAL','FAIL')), manual_review_notes TEXT, -- 创建时间
    FOREIGN KEY (run_id) REFERENCES eval_runs(id) ON DELETE CASCADE,
    FOREIGN KEY (case_id) REFERENCES eval_cases(id)
);
CREATE TABLE eval_runs (
    id                    TEXT PRIMARY KEY,                       -- 一次批量评测 UUID
    model_name            TEXT NOT NULL,                          -- 使用的模型名
    config_note           TEXT,                                   -- 本次改动说明（切分参数/提示词版本等）
    total_cases           INTEGER NOT NULL,                       -- 评测样本总数
    retrieval_hit_rate    REAL,                                   -- 检索命中率
    point_coverage_rate   REAL,                                   -- 回答要点覆盖率
    citation_accuracy     REAL,                                   -- 引用准确率
    tool_success_rate     REAL,                                   -- 工具调用成功率
    avg_latency_ms        REAL,                                   -- 平均延迟（毫秒）
    report_path           TEXT,                                   -- 导出 CSV/JSON 报告路径
    created_by            INTEGER,                                -- 执行人，关联 users.id
    created_at            TEXT NOT NULL DEFAULT (datetime('now')),-- 创建时间
    FOREIGN KEY (created_by) REFERENCES users(id)
);
CREATE TABLE messages (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,             -- 消息主键，自增
    session_id     TEXT NOT NULL,                                 -- 所属会话，关联 sessions.id
    role           TEXT NOT NULL CHECK (role IN ('user','assistant','tool','system')), -- 消息角色
    content        TEXT NOT NULL,                                 -- 消息内容
    tool_call_id   TEXT,                                          -- 工具调用 ID（role=tool 时关联）
    citations_json TEXT,                                          -- assistant 回答的引用来源 JSON
    created_at     TEXT NOT NULL DEFAULT (datetime('now')), trace_id TEXT
    REFERENCES traces(id) ON DELETE SET NULL,       -- 创建时间
    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
);
CREATE TABLE sessions (
    id         TEXT PRIMARY KEY,                                  -- 会话 UUID
    user_id    INTEGER NOT NULL,                                  -- 所属用户，关联 users.id
    title      TEXT NOT NULL DEFAULT '新会话',                     -- 会话标题
    created_at TEXT NOT NULL DEFAULT (datetime('now')),           -- 创建时间
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),           -- 最后更新时间
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);
CREATE TABLE traces (
    id              TEXT PRIMARY KEY,                             -- 单次运行 UUID
    session_id      TEXT NOT NULL,                                -- 所属会话，关联 sessions.id
    user_id         INTEGER NOT NULL,                             -- 提问用户，关联 users.id
    user_query      TEXT NOT NULL,                                -- 用户原始问题
    final_answer    TEXT,                                         -- 最终回答
    steps_json      TEXT NOT NULL,                                -- 每步 Reason/Act/Observe 摘要、工具名、参数、错误、耗时
    tool_call_count INTEGER NOT NULL DEFAULT 0,                   -- 工具调用总次数
    elapsed_ms      INTEGER NOT NULL DEFAULT 0,                   -- 总耗时（毫秒）
    status          TEXT NOT NULL DEFAULT 'success' CHECK (status IN ('success','error','max_steps')), -- 运行状态
    created_at      TEXT NOT NULL DEFAULT (datetime('now')), model_name TEXT, citation_status TEXT
    CHECK (citation_status IS NULL OR citation_status IN
        ('not_required','no_evidence','verified','missing','invalid','partial')), prompt_tokens INTEGER
    CHECK (prompt_tokens IS NULL OR prompt_tokens >= 0), completion_tokens INTEGER
    CHECK (completion_tokens IS NULL OR completion_tokens >= 0), total_tokens INTEGER
    CHECK (total_tokens IS NULL OR total_tokens >= 0), error_code TEXT,      -- 创建时间
    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE,
    FOREIGN KEY (user_id) REFERENCES users(id)
);
CREATE TABLE users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,              -- 用户主键，自增
    username      TEXT NOT NULL UNIQUE,                           -- 登录名，唯一
    password_hash TEXT NOT NULL,                                  -- 密码哈希（不存明文）
    role          TEXT NOT NULL CHECK (role IN ('student','admin')), -- 角色：student 学生 / admin 教师或管理员
    created_at    TEXT NOT NULL DEFAULT (datetime('now'))         -- 创建时间
);
CREATE INDEX idx_messages_session ON messages(session_id);
CREATE INDEX idx_traces_session   ON traces(session_id);
CREATE INDEX idx_traces_user      ON traces(user_id);
CREATE INDEX idx_chunks_doc       ON chunks(doc_id);
CREATE INDEX idx_eval_results_run ON eval_results(run_id);
CREATE INDEX idx_bad_cases_trace  ON bad_cases(trace_id);
CREATE INDEX idx_documents_status_processing
    ON documents(status, processing_status, created_at DESC);
CREATE INDEX idx_documents_file_sha256
    ON documents(file_sha256);
CREATE INDEX idx_chunks_chapter_section
    ON chunks(chapter_no, section_id, chunk_idx);
CREATE INDEX idx_chunks_type_status
    ON chunks(chunk_type, status);
CREATE INDEX idx_chunks_vector_status
    ON chunks(vector_status, status);
CREATE INDEX idx_messages_trace
    ON messages(trace_id);
CREATE INDEX idx_traces_created
    ON traces(created_at DESC);
CREATE INDEX idx_bad_cases_status
    ON bad_cases(resolved, created_at DESC);
CREATE INDEX idx_eval_results_case
    ON eval_results(case_id);
DELETE FROM "sqlite_sequence";
COMMIT;
PRAGMA user_version=1;
