# 漫剧工坊 · AI 漫剧制作平台

画布节点式工作流：**剧本 → 分镜 → 机位 → 分镜图 → 视频片段 → 成片**。
规则内核为 `short-drama-director` V7.4.26（1 总控 + 12 子技能 · 四层纵深），
平台的剧本层/分镜层/机位层把这套技能的硬规则**结构化成表、枚举与校验器**。

## 技术构成

| 层 | 选型 |
|---|---|
| 后端 | Python 3.13 + FastAPI + SQLAlchemy 2.0 async + asyncmy |
| 前端 | Vite + React 19 + TypeScript strict + Tailwind 4 |
| 数据库 | MySQL 8.1（库 `ai_drama`，Alembic 迁移） |
| 画布 | @xyflow/react（无限画布 + 自定义节点） |
| 异步任务 | MySQL 持久化队列 + asyncio 轮询（P4 接入） |
| 外部驱动 | MCP server（streamableHttp + stdio）→ WorkBuddy 连接器 |

## 启动

一键（推荐，在自己终端里跑，进程会常驻）：

```bash
./scripts/dev.sh start      # 起前后端，已在跑则跳过
./scripts/dev.sh status     # 看端口 + 后端健康
./scripts/dev.sh logs       # 跟日志
./scripts/dev.sh restart    # 重启
./scripts/dev.sh stop       # 停
```

日志在 `.run/logs/`，pid 在 `.run/`。端口可用环境变量覆盖：
`BACKEND_PORT=8000 FRONTEND_PORT=5273 ./scripts/dev.sh start`。

手动启动：

```bash
# 后端（:8000）
cd backend
uv sync
uv run alembic upgrade head          # 首次
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000

# 前端（:5273）
cd frontend
npm install
npm run dev -- --port 5273
```

打开 http://127.0.0.1:5273 登录。

内置管理员账号（可直接登录，登录框填账号名而非邮箱）：

```
账号  admin
密码  123456
```

需要改账号/密码/重置时跑脚本（幂等，保留原有项目、PAT 与积分）：

```bash
cd backend
uv run python scripts/set_admin.py                        # 重置为 admin / 123456
uv run python scripts/set_admin.py --account root --password abcd1234
```

## 接口概览

- REST：`/api/v1/*`（JWT）
- MCP：`POST /mcp`（`Authorization: Bearer <PAT>`）
- 健康检查：`GET /healthz`

## WorkBuddy 连接器

在 `~/.workbuddy/mcp.json` 中加入：

```jsonc
"aidrama": {
  "type": "streamableHttp",
  "url": "http://127.0.0.1:8000/mcp",
  "headers": { "Authorization": "Bearer <PAT>" },
  "timeout": 180000
}
```

PAT 在平台内签发（`POST /api/v1/admin/pats`），scope 分 `read` / `write` / `generate`。
**MCP 侧完全继承该用户的积分余额与项目权限，没有计费旁路。**

配好后需要在连接器管理页右上角「自定义连接器」点一次**信任**才会启用。

自测（不依赖 WorkBuddy）：

```bash
cd backend
uv run python scripts/mcp_selftest.py <PAT>       # 连通性与基础工具
uv run python scripts/mcp_image_test.py <PAT>     # 出图全链路
uv run python scripts/mcp_skill_test.py <PAT>     # 技能工具
uv run python scripts/p4_selftest.py              # P4 40 项断言
uv run python scripts/p5_selftest.py              # P5 29 项（无需 key）
uv run python scripts/p6_selftest.py              # P6 30 项（自带 LLM 桩）
```

MCP 工具共 26 个：项目 4 / 锁 3 / 剧本 3 / 分镜 5 / 资产与生成 7 / 技能 4。

## 实施进度

| 阶段 | 内容 | 状态 |
|---|---|---|
| P0 | 骨架 + JWT + MCP 连通 + 项目列表 | 已完成 |
| P1 | 项目 CRUD + 七道锁向导 | 已完成 |
| P2 | 画布内核 + ToonFlow 导入 | 已完成 |
| P3 | 导演层：剧本 → 分镜 → 机位 | 已完成 |
| P4 | 资产管理 + 图片生成 | 已完成 |
| P5 | 视频生成 + 管理员密钥管理 | 已完成 |
| P6 | 技能系统 + Agent | 已完成 |
| P7 | 合成 + 管理后台收尾 | 待做 |

## 画布（P2）

无限画布上把**剧本 → 素材 → 分镜图 → 视频**串成可复用链路。
参考了 ToonFlow（Vue Flow 生态）与 beefTV（秘塔在线版）的形态，节点参数全部内嵌在节点上，不弹窗。

### 节点与端口

| 节点 | 输入 | 输出 | 说明 |
|---|---|---|---|
| 文本 | — | STRING | 可绑分集（正文来自剧本），也可自由写 |
| 素材 | — | IMAGE/VIDEO/AUDIO | 图/视频/音频预览 + 锚点 `@CHR-001` |
| 图片生成 | STRING/IMAGE | IMAGE | 上游素材自动作为参考图 |
| 视频生成 | STRING/IMAGE/VIDEO/AUDIO | VIDEO | 头行摘要 `768P · 9:16 · 6s` |
| 合成 | VIDEO/AUDIO | VIDEO | 占位，ffmpeg 在 P7 |
| Agent | STRING | STRING | 占位，当前用项目页的对话入口 |

连线合法性靠**端口数据类型**判断，不靠"节点类型配对表"——那样每加一种节点都要改矩阵。
认识的节点少、导入的节点多时，认不出的节点保留成 `unknown` 并显示原始 JSON，不静默删除。

### 节点内参数（对齐 beefTV）

- **视频节点头行直接显示 `768P · 9:16 · 6s`**，不用点开才知道当前档位
- 分辨率 / 比例 / 秒数都是**分段按钮**，一眼看全所有可选项
- 底部实时显示 `字数/7000 · 预计 N 点`，价格来自 `price_rule`，不写死
- 连线素材后出现 `@CHR-001` 按钮，点一下把锚点插进提示词

### 机位预设

13 个预设，对齐 beefTV「3D 导演台」那套命名（正面中景 / 侧面跟拍 / 45°俯拍 / 低角度仰拍 / 过肩镜头 / 鸟瞰全景…），
但**每一个都过了 M1 校验**：中景/全景不允许 90° 侧拍，所以「侧面跟拍」用的是中近景 + 斜角 30-60°，不是 90°。

### 保存与版本

| 环节 | 做法 |
|---|---|
| 存储 | 整份 JSON 存 `canvas.doc_json`，不拆节点表（一份 200 节点的画布约 200KB，单次 UPDATE 原子落盘） |
| 并发 | `head_revision` 乐观锁，不匹配返回 **409 + 当前文档**，前端可「拉最新」或「强制覆盖」 |
| 自动保存 | 2.5s debounce；**按内容指纹判断是否真改动**，否则刷新估价这类内部更新会一直显示"未保存" |
| 版本 | 每个 revision 都留快照（最近 20 份），可只读预览与恢复。**不做内容去重**——去重会造成"版本号存在但快照缺失"，点恢复直接 404 |
| 严格校验 | 保存路径 `strict=True`：`nodes` 不是数组就报错，**绝不用空文档覆盖**用户的画布 |

### 与结构化数据互通

- **从分集铺开**：剧本节点（场/节拍摘要）+ 每段一个视频节点，自动连线。段节点带 `segment_id`，
  点「↻」可从段刷新时长/镜头数/质检状态
- **画布上生成**：结果回写 `segment.render_asset_id`，并在源节点右侧自动生成素材节点连起来

ToonFlow 导入做了三处容错（都是真实工程里的坑）：
`model` 是字符串化 JSON `"[\"apiMart\",\"seedance-2.5\"]"`、`resolution` 是小写 `"480p"`、
edge id 带 `vueflow__edge-` 前缀。未接入的模型保留节点但标黄，改模型即可生成。

```bash
cd backend
uv run python scripts/p2_selftest.py    # 33 项：导入 / 冲突 / 版本 / 分集 / 估价
uv run python scripts/ui_p2.py /tmp/x   # 界面截图
```

## 技能与 Agent（P6）

### 技能系统

兼容 WorkBuddy 的 `SKILL.md`（YAML frontmatter + Markdown 正文），三种安装来源：
**本地目录（白名单）** / **zip 上传** / **远端 URL**。装进来的技能在磁盘上有一份拷贝
（`data/skills/<name>/`），不是只存路径 —— 因为上传与 URL 来源本来就没有本地目录。

| 环节 | 做法 |
|---|---|
| frontmatter | 先走 `yaml.safe_load`，失败退回逐行解析 —— 真实技能里 `description` 常带中文冒号、引号没闭合 |
| 落盘 | 先拷到 `.staging/`，解析成功再原子替换，失败不会破坏已装旧版本 |
| zip 安全 | 拒绝 `../` 越界（zip slip）与解压后 >100 MiB |
| 读文件 | 一律经 `_safe_path()`，`../../../etc/passwd` 直接拒 |

### 渐进式披露：L0 / L1 / L2 / L3

`short-drama-director` 正文 8.6 万字符 + 48 份参考，全量注入约 5.5 万 token。
装配后 **3973 字符 ≈ 1986 token，压了 20 倍以上**，且没丢导航能力：

| 层 | 内容 | 实测 |
|---|---|---|
| L0 | 平台骨架：锁状态、硬规则、工具清单、回复风格 | 1010 字符 |
| L1 | 技能索引：每个技能一行（名字/版本/一句话用途） | 180 字符 |
| L2 | **技能地图**：章节大纲（34 章）+ 参考清单，**不含正文** | 2753 字符 |
| L3 | `read_skill_file(section=...)` 读单章、`search_skill` 搜关键词 | 按需 |

核心取舍是 **L2 给地图不给正文**。模型看 34 行章节标题就能判断该翻哪一章，
比塞 8 万字符正文有效得多。

错误提示做成可自动修复的：把参考文件名误当章节名时，返回
`改用 read_skill_file(skill='...', path='references/camera-specs-15rules.md')`，
模型一轮就能改对，不会反复试错烧上下文。

### Agent

| 项 | 做法 |
|---|---|
| 接入点 | OpenAI 兼容（DeepSeek / 月之暗面 / Ollama / vLLM 都行），`base_url` + `model` 可配 |
| Key | 管理员在 `/admin → 供应商 → DeepSeek` 填，**即时生效不用重启** |
| 流式 | SSE，事件 `start / round / text / tool_start / tool_end / notice / done / error` |
| 心跳 | 每 10 秒发注释行，出图等 90 秒时不会被代理判死 |
| 会话 | `agent_session` + `agent_message` 全量落库，历史裁剪以「assistant/tool 配对完整」为边界 |
| 轮次 | 默认最多 8 次工具往返，超了强制收口并提示「继续」 |

工具 17 个：读项目/枚举、剧本三件（列集 / 读整集 / 整集写入）、分镜五件（列段 / 整段写入 /
改机位 / 节拍对账 / 编译 / 质检）、生成三件（出图同步等 90s / 出视频返回 task_id / 查任务）、
技能三件（列 / 读 / 搜）。

设计上的两个硬约束：**一次落一整块**（整集/整段落库，不是逐字段），
**错误必须可修复**（非法机位返回合法枚举，不返回「参数错误」）。

```bash
cd backend
uv run python scripts/p6_selftest.py       # 30 项：装技能 → 装配 → 工具循环 → 落库
uv run python scripts/mcp_skill_test.py <PAT>   # 12 项：MCP 侧技能工具
```

`p6_selftest.py` **不需要真实 LLM key** —— 它自己起 `scripts/mock_llm.py`
（OpenAI 兼容桩，按轮次返回 `get_camera_enums → upsert_episode → upsert_segment`），
把 DeepSeek 的 base_url 临时指过去，测完恢复原配置。真 key 只能证明"模型会说话"，
桩能证明"循环、工具分发、落库、SSE 都对"。

## 供应商密钥（管理员）

`/admin` 页面可配 key，**改完即时生效，不用重启进程**：

| 项 | 做法 |
|---|---|
| 存储 | `provider_config.api_key_enc`，AES-256-GCM（密钥来自 `ENCRYPTION_KEY`） |
| 回显 | 只回 `key_hint`（尾 4 位）+ `source`（db / env / none），永不回明文 |
| 优先级 | 库内配置 > `.env`；清空即回落到 `.env` |
| 迁移 | 首次启动自动把 `.env` 里已有的 key 加密迁进库 |
| 取用 | runner 每次提交前现查，所以换 key 不必重启用例 |

页面另有「技能」「用户与充值」「价目表」三个 tab：技能支持一键导入本地套装 / zip / URL，
充值支持负数扣减，价目可逐条改（图片按张、视频按秒）。

## 视频生成（P5）

**Provider** `app/providers/compshare_video.py` — CompShare / MiniMax-H3。

| 要点 | 处理 |
|---|---|
| 状态八态 | `scheduled/moderating/queued → 排队`、`running → 运行`、`succeeded`、`failed/cancelled/blocked/rejected → 失败` |
| **`running → queued`** | **平台自动重试，绝不判失败**（`parse_task` 纯函数，可单测） |
| 首尾帧 | `role=first_frame / last_frame`，与参考素材**互斥**，本地先校验 |
| 参考素材 | 图 ≤9 / 视频 ≤3 / 音频 ≤3、合计 ≤12；音频不能单独用 |
| 计费 | 按秒预占（480P=30 / 768P=60 / 1080P=110 / 2K=130 / 4K=160 点/秒），结算用 `usage.total_seconds` 实际值 |
| 校验 | 时长 4~30s、分辨率区分大小写、画幅白名单；**参数校验先于 key 检查** |

**段成片** 分镜台每段底部一个「段成片」区块：自动从镜头拼提示词、首帧取镜 1 的分镜图、
显示「点/秒 × 秒 = 总点数」，生成后原地播放并回写 `segment.render_asset_id`。

自测：

```bash
cd backend
uv run python scripts/p5_selftest.py    # 29 项：状态语义 / 参数校验 / 定价（无需 key）
uv run python scripts/p5_api_test.py    # 19 项：API 链路 + 假 key 失败退款
```

## 资产与生成（P4）

**资产库** `asset` 表统一登记图/视频/音频/文本，只存相对路径；8 种角色（角色/场景/道具/分镜图/段视频/配乐…），
支持锚点 `@CHR-001` 归位。上传走原子写（`.part` → `os.replace`），图片自动出 640px WebP 缩略图。
访问用 **HMAC 签名 URL**（6 小时），因为 `<img src>` 带不了 Authorization 头。

**生成链路** 提交 → 预占积分 → 供应商 → 轮询 → **下载落盘** → 登记资产 → 结算退差额。

| 环节 | 实现要点 |
|---|---|
| 队列 | MySQL `generation_task` + `FOR UPDATE SKIP LOCKED`，不引 Redis |
| 租约 | `lease_until` 到期可被重新认领，进程被 kill 后任务自动续跑 |
| 幂等 | 同项目同目标同提示词，60 秒内复用同一任务；`force=true` 强制重出 |
| 计费 | `SELECT ... FOR UPDATE` 锁账户行 + `CHECK(available>=0)` + 流水幂等键 |
| 超时 | `deadline_at` 到期由 sweeper 判失败并全额退款 |
| 落盘 | 成功即下载（图片 URL 仅 5 小时），落盘失败不算成功 |

**供应商可插拔**：`app/providers/` 下 `xibapi`（gpt-image 系列）与 `mock`（占位图，供无 key 时跑通链路）。
未配置 `XIBAPI_API_KEY` 时自动落到 mock —— 队列、计费、落盘都是真的，只是画面是占位。

**定价** 存 `price_rule` 表，管理员可改，不写死在代码里。默认 1K=10 点、2K=18 点、4K=35 点。

**前端** 分镜台每行一个「出图」格（缩略图/进度环/重试三态），段级「出图 · 缺 N」批量补图，
点缩略图看大图并「重新生成」；独立资产库页 `/projects/:id/assets`。

## 导演层（P3）

三块结构化能力，全部可机检：

**剧本层** `script_episode → script_scene → script_beat`
节拍是分镜的锚点，镜头必须认领连续节拍区间。台词时长按 3.5~6 字/秒倒推。

**分镜层** `storyboard_segment → storyboard_shot`
段 = 一次视频生成（≤15s/≤30s），与画布视频节点 1:1；镜不占画布节点，在段内展开。

**机位层** 三要素枚举 + 七条校验

| 规则 | 内容 | 级别 |
|---|---|---|
| M1 | 中景/全景禁止 90° 侧拍，必须 30°–60° 斜角 | FAIL |
| M2 | 严禁连续两镜同景别 + 同机位 | WARN |
| M3 | 同运镜 ≤2s、同景别 ≤3s | WARN |
| M4 | 15s 内切换 5–8 次（打戏向基准） | INFO |
| M5 | 段内镜时长之和必须等于段目标时长 | FAIL |
| M6 | 极微距↔极宏观对跳仅限大招段 | INFO |
| M7 | 首镜必须有一个具名锚定主体 | WARN |

**七段式编译器**：段1画幅风格 → 段2场景资产 → 段3核心人物 → 段4站位声明 →
段5时间轴分镜 → 段6音效 → 段7强制禁止项（段8/9 仅选定导演卡时才有）。
三族锚点 `@CHR-` / `@SCN-` / `@PRP-` 自动从场的出场角色生成。

**字数门禁**（以 `gate_check.py` 实装值为准，非文档旧口径）：

| 模型 | 软上限 | 硬上限 |
|---|---|---|
| Seedance 2.5 | 2600 | 3000 |
| Seedance 2.0 | 1900 | 2000 |
| MiniMax H3 | 3500（建议） | 7000（API 硬限） |
| 篇级兜底 C4 | — | 4500 |

完整设计见 `~/.workbuddy/plans/blazing-thunder-lovelace-y4B_ppMU.md`。

## 已知约束

- 单 uvicorn worker（多 worker 会分裂 SSE 广播）
- 系统盘仅剩 11 GiB → 资产有配额与清理策略
- 图片供应商生成结果 URL **5 小时过期**，必须落盘后才算成功
