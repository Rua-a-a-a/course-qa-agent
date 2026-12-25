# 课程知识库问答 Agent

基于《软件工程导论（第6版）》的课程学习问答系统。学生端支持注册、登录、多轮教材问答、引用及原图查看；管理员端支持账号、资料审核与发布、Trace、评测、Bad Case 与回归样本管理。

## 项目信息

- 项目名称：基于 RAG 与 ReAct 的软件工程课程知识库问答 Agent 平台
- 项目类型：软件工程课程设计
- 项目成员：陈\*野、陈\*龙、毕\*康
- 仓库维护者：Rua-a-a-a
- 项目地址：https://github.com/Rua-a-a-a/course-qa-agent

## 项目结构

```
course-qa-agent/
├── app/                 Python 后端：Agent、检索、工具、Web API
├── frontend/            Vue 前端、锁定依赖、前端测试
├── data/
│   ├── chunks/          已审核知识库语料、扩充向量与完整性清单
│   ├── visual_assets/   111 份教材图表及公式原图
│   └── source/          教材原 PDF 放置目录（未附 PDF）
├── models/              本地 BGE-M3 模型放置目录（未附模型权重）
├── deploy/              Dockerfile、Nginx、空数据库结构
├── scripts/             按数据库、知识库、部署、评测、冒烟测试分类
├── tests/               独立、可重复执行的 Python 测试
├── evaluation/          评测集、历史对照数据及报告输出目录
├── docs/                使用、维护及交付验收说明
├── compose.yaml         Docker Compose
├── .env.example         环境变量模板
└── requirements.txt     Python 依赖
```

## 一、推荐：Docker 部署（Windows）

此前验收的环境为 Docker Desktop + WSL 2 + NVIDIA RTX 4060 Laptop GPU。需要支持 GPU 的 Docker Linux 容器环境，足够的磁盘空间及 BAAI/bge-m3 模型。包含源码和知识语料，不包含平台依赖、模型权重或真实 API Key；并非无需安装的 Windows EXE。

1. 解压到一个**新的**目录；不要覆盖原开发工程。
2. 把原项目的 `models` 内完整 BGE-M3 模型/缓存复制到新项目的 `models` 下，保持原目录结构；也可在 .env 配置 DOCKER_MODEL_DIR 指向已有模型目录。详见 models/README.md。
3. 在根目录的 CMD 中执行：

```cmd
copy .env.example .env
```

用编辑器在 .env 填写自己的 DEEPSEEK_API_KEY。不要把该文件提交或截图公开。Docker Desktop 必须已启动。旧工程如在占用 18000/18080，请先进入旧工程目录执行 `docker compose stop`；不要删除旧数据卷。返回新工程：

```cmd
docker compose build
docker compose run --rm --no-deps backend python -c "import torch; assert torch.cuda.is_available(); print(torch.__version__, torch.cuda.get_device_name(0))"
docker compose run --rm --no-deps backend python -m scripts.deployment.initialize
docker compose up -d
docker compose ps
curl.exe http://127.0.0.1:18000/api/health
```

初始化会提示分别输入 student01、admin01 的密码（8—128 位，输入不回显），自动建立第1—6章知识库，注册 356 个知识块、111 项图表公式资产。**不需要额外执行旧的分步迁移或扩充向量导入命令。** 成功标志为 `SEED READY: 356 chunks; student01 and admin01 created.`。

打开本机浏览器：

- 学生/管理员登录： http://127.0.0.1:18080
- 后端 API 文档： http://127.0.0.1:18000/docs

执行知识库真实工具验收：

```cmd
docker compose exec backend python -m scripts.deployment.verify
```

停止：`docker compose stop`。以后启动：`docker compose up -d`，无需重复初始化和构建。修改源码后可执行 `docker compose up -d --build`。正常停止不会删除账号或问答数据。禁止随意执行 `docker compose down -v`，它会删除当前数据卷。

交付版 Compose 项目名为 `course-qa-agent-release`，与原项目数据卷不同。不会自动导入旧项目用户、会话、Trace 或密钥，旧数据保留在原工程。

## 二、本地开发运行（可选）

要求 Python 3.11、Node.js 22、NVIDIA CUDA 环境及本地模型。在新工程根目录的 CMD 中：

```cmd
python -m venv .venv
.venv\Scripts\activate
python -m pip install "torch==2.12.1+cu130" --index-url https://download.pytorch.org/whl/cu130
python -m pip install -r requirements.txt
copy .env.example .env
```

填写自己的 API Key，复制模型。首次初始化并启动后端：

```cmd
python -m scripts.deployment.initialize --local
python -m uvicorn app.api.main:app --host 127.0.0.1 --port 8000
```

另开 CMD：

```cmd
cd frontend
npm ci
npm run dev
```

浏览器打开 http://127.0.0.1:5173。不要让本地开发版与旧工程共用 SQLite 或 Chroma 目录。

## 三、测试和使用

在根目录运行 `python -m unittest discover -s tests -v`。
前端运行 `cd frontend`、`npm ci`、`npm test`。
完整操作和验证边界见 docs/使用与维护.md、docs/交付验收.md。

本项目以教材资料为依据提供辅助学习，不代表教材校勘已逐字完成人工审核。回答及引用需结合原教材复核。当前覆盖第1—6章，计划课程范围第1—8章。
