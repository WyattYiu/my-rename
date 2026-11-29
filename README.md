# my-rename

**通过 CloudDrive2 原生 API 读取 115 / 123 网盘影视文件，按 TMDB + 媒体探测信息重命名或整理到分类目录。**

my-rename 面向「NAS 上已经跑着 CloudDrive2」的场景：扫描、探测、改名全部走 CD2 gRPC，**不需要把 CloudNAS 挂载进容器，也不会下载、重新上传或转码视频**。

- 后端：Python 3.12+ / FastAPI / SQLite
- 探测：ffprobe + MediaInfo（本地探测）；CD2 远程探测走 ffprobe
- 前端：原生 HTML / CSS / JS，无构建步骤
- 部署：Docker Compose（推荐）或本地 Python 直接运行

---

## 功能

| 能力 | 说明 |
| --- | --- |
| CD2 原生 API | `GetSubFiles` 列目录、`GetDownloadUrlPath` 取流探测、`RenameFile` / `MoveFile` / `CreateFolder` 执行整理 |
| TMDB 匹配 | 电影 / 剧集搜索，中英文标题、年份、类型、热度综合打分；支持手动改匹配、按 TMDB ID 精确匹配 |
| 双模式 | 原地重命名（只改文件名）与目录整理（电影 / 电视剧 / 动漫 / 综艺 / 纪录片 五个一级分类） |
| 双模板集 | 原地模板与目录整理模板完全独立，都可在设置页编辑 |
| 媒体探测 | ffprobe + MediaInfo 双引擎；本地探测额外做多帧解码，识别 HDR Vivid / HDR10+ 等动态元数据 |
| HDR / 音轨 | Dolby Vision P5/P7/P8、HDR10、HDR10+、HLG、HDR Vivid；Atmos、DTS:X、Audio Vivid 等 |
| 多媒体库 | 每个媒体库独立任务，可并行扫描（最多 5 组），结果合并展示 |
| 安全执行 | 先预览、字段校验、冲突检测；确认后才执行；SQLite 记录操作并支持整批撤销 |
| Web UI | 分组列表、海报、搜索、状态筛选、点击复制、手机 / 平板自适应 |
| 访问控制 | 可选 HTTP Basic 登录；默认只监听本机 / 局域网 |

---

## 工作原理

```text
CD2 gRPC
  ├─ GetSubFiles              枚举媒体库目录
  ├─ GetDownloadUrlPath       获取 HTTP 流地址
  │    └─ ffprobe             读取容器 / 视频 / 音频 / HDR 信息
  ├─ TMDB API                 匹配标题、年份、季集、分类
  ├─ 生成改名 / 移动计划        字段校验 + 冲突检测
  └─ RenameFile / MoveFile    执行；记录到 SQLite，可撤销
```

全程不依赖 FUSE 挂载；CD2 与被扫描的网盘需要保持在线。

---

## 命名来源

改名结果只来自 **TMDB** 和 **媒体探测**：

| 字段 | 来源 |
| --- | --- |
| 标题、年份、TMDB ID、原始标题、单集标题 | TMDB（或手动匹配覆盖） |
| 分辨率、帧率、编码、位深、HDR、音轨、容器 | ffprobe / MediaInfo |
| `SxxEyy` | 仅用于定位 TMDB 单集；单集标题来自 TMDB |
| 片源、发布组、版本 | 默认不参与命名；可开启文件名标签 |

文件名只用于搜索 TMDB 和解析季集。**没有 TMDB 匹配时不会用文件名兜底生成新名称**；探测失败的技术字段同样保持为空，交由校验拦截。

---

## 部署方式一：docker-compose.yml（推荐）

使用仓库根目录的 `docker-compose.yml` 构建并启动容器。需要 Docker Engine 与 Compose v2（命令为 `docker compose`，不是旧的 `docker-compose`）。

### 环境要求

- 已有并运行中的 CloudDrive2（115 / 123 网盘已挂载到 CD2）
- Docker + Docker Compose
- Linux / NAS（绿联 UGOS、群晖等）；默认使用 `network_mode: host`
- 宿主端口 `8099` 空闲

### 启动

```bash
git clone https://github.com/WyattYiu/my-rename.git
cd my-rename
cp .env.example .env
# 按需修改 .env：PUID / PGID、WEB_PASSWORD、TMDB_TOKEN、CD2_URL
docker compose up -d --build
docker compose ps
```

打开 `http://NAS_IP:8099`。

### docker-compose.yml 示例

仓库里的 `docker-compose.yml` 可以精简成下面这样：

```yaml
services:
  my-rename:
    build: .
    image: wyattyiu/my-rename:latest
    container_name: my-rename
    restart: unless-stopped
    # host 网络：容器直接监听宿主 8099
    network_mode: host
    environment:
      TZ: Asia/Shanghai
      PORT: "8099"
      CD2_URL: http://127.0.0.1:19798
      PUID: "1000"
      PGID: "10"
      UMASK: "002"
    volumes:
      - ./data:/data
      # 可选：挂载 CD2 的 CloudNAS 目录，启用本地 MediaInfo / NFO / 海报处理
      # - /volume1/docker/cd2/CloudNAS:/cloud:rslave
    logging:
      driver: json-file
      options:
        max-size: "20m"
        max-file: "1"
```

关键点：

- `build: .`：使用当前仓库构建镜像；`image:` 同时给构建结果打标签；
- `network_mode: host` 与 `ports` **不能同时使用**，否则 Docker 会报
  `Port mapping is incompatible with network_mode: host`。host 网络下容器直接占用宿主 `8099`，不需要 `ports`；
- 如果必须使用 `ports: ["8099:8099"]`，请删除 `network_mode: host`，并改用桥接网络；此时 `CD2_URL` 需要指向宿主机（Linux 用宿主机 IP，macOS / Windows 可用 `host.docker.internal`）；
- `./data:/data` 必须保留，配置、数据库、历史都在里面；
- 挂载 CloudNAS 是可选项。不挂载时扫描、探测、改名全部走 CD2 API；挂载后可启用本地 MediaInfo、NFO / 海报等处理。

### 可选：直接使用已发布镜像

不想本地构建时，可以用 `docker-compose.hub.yml` 拉取已发布镜像：

```bash
docker compose -f docker-compose.hub.yml pull
docker compose -f docker-compose.hub.yml up -d
```

镜像：

```text
wyattyiu/my-rename:0.3.19
wyattyiu/my-rename:latest
```

### 更新

源码构建方式：

```bash
git pull
docker compose up -d --build
```

镜像方式：

```bash
docker compose -f docker-compose.hub.yml pull
docker compose -f docker-compose.hub.yml up -d
```

### 数据目录

Compose 只挂载一个目录：

```yaml
volumes:
  - ./data:/data
```

里面保存：

```text
data/config.json      # 设置、TMDB Token、CD2 连接信息、模板
data/my-rename.db     # 扫描任务、批次、操作历史、探测缓存
```

迁移或备份时复制整个 `data/` 即可。

### 常用环境变量

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `PORT` | `8099` | 监听端口；host 网络下直接占用宿主端口 |
| `PUID` / `PGID` | `1000` / `10` | 运行用户；需对 `./data` 有写权限 |
| `UMASK` | `002` | 新建文件权限掩码 |
| `TZ` | `Asia/Shanghai` | 时区 |
| `TMDB_TOKEN` | 空 | TMDB v4 Read Access Token 或 v3 API Key；也可在设置页填写 |
| `PROXY_URL` / `TMDB_PROXY` | 空 | TMDB API 与图片的 HTTP 代理，不代理 CD2 |
| `CD2_URL` | `http://127.0.0.1:19798` | CD2 地址；host 网络下 CD2 就在本机 |
| `CD2_USERNAME` / `CD2_PASSWORD` / `CD2_TOKEN` | 空 | CD2 登录凭据；也可在「CD2 助手」页填写 |
| `CD2_ROOT` | `/cloud` | CD2 本地挂载根（仅本地探测使用） |
| `CD2_WATCH_DIRS` | 空 | 需要监听的 CD2 目录，逗号分隔 |
| `WEB_USERNAME` / `WEB_PASSWORD` | `admin` / 空 | 设置密码后启用 HTTP Basic 登录，强烈建议暴露到局域网外时开启 |
| `DEEP_HDR` | `always` | 动态 HDR 解码策略 |
| `AUDIO_PREFER_LANG` | 空 | 优先音轨语言，如 `zh` |
| `MYRENAME_ROOTS` | 空 | 媒体库列表；JSON 数组或 `名称=路径;名称=路径` |
| `LOG_LEVEL` | `INFO` | 日志级别 |

环境变量在启动时覆盖 `config.json` 中的同名字段。

---

## 部署方式二：本地运行

适合 Mac / Windows / Linux 本机调试，或没有 Docker 的环境。

### 依赖

- Python **3.12+**
- FFmpeg / ffprobe（建议 **6.1+**，动态 HDR 解码更完整）
- MediaInfo（建议 **26.10+**；旧版本对 HDR Vivid、Audio Vivid 支持不完整）
- 可访问的 CloudDrive2

macOS：

```bash
brew install ffmpeg mediainfo
```

Ubuntu / Debian：

```bash
sudo apt update
sudo apt install -y ffmpeg mediainfo python3 python3-venv
```

> Ubuntu 24.04 自带的 MediaInfo 版本较旧。需要完整的 HDR Vivid / Audio Vivid 识别时，建议使用 Docker 镜像，或从 MediaArea 安装 26.10 的 deb 包。

### 安装与启动

```bash
git clone https://github.com/WyattYiu/my-rename.git
cd my-rename

python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt

DATA_DIR="$PWD/data" uvicorn app.main:app --host 0.0.0.0 --port 8099
```

打开 `http://127.0.0.1:8099`。

本地运行时 CD2 地址通常是：

```bash
CD2_URL="http://127.0.0.1:19798" \
DATA_DIR="$PWD/data" \
uvicorn app.main:app --host 0.0.0.0 --port 8099
```

如果 CD2 在另一台机器上，把 `127.0.0.1` 换成对应 IP。也可以启动后在「设置 → CD2」或「CD2 助手」里修改。

### 本地运行与 Docker 的差异

| 项目 | Docker | 本地 |
| --- | --- | --- |
| MediaInfo | 固定 26.10 | 取决于系统安装版本 |
| FFmpeg | Ubuntu 24.04 仓库版本（6.1） | 取决于系统安装版本 |
| 网络 | `network_mode: host` | 直接监听宿主端口 |
| 数据目录 | 容器 `/data`，映射到 `./data` | `DATA_DIR` 指向的目录 |
| HDR Vivid / Audio Vivid | 开箱即用 | 需要较新的 MediaInfo / FFmpeg |

---

## 首次配置

1. 打开 Web UI，进入 **设置**：
   - 填写 TMDB Token（v4 Read Access Token 或 v3 API Key）；
   - 配置代理（如果 TMDB 访问受限）；测试 TMDB API 与图片连通性；
   - 如需登录保护，设置 `WEB_PASSWORD` 后重启。
2. 进入 **CD2 助手**：
   - 填写 CD2 地址、用户名 / 密码（或 Token）；
   - 测试连接，确认可以浏览网盘目录。
3. 进入 **扫描整理 → 选择目录**：
   - 从 CD2 目录树中逐级选择媒体库，可多选；
   - 每个媒体库可独立选择「原地」或「目录整理」；
   - 目录整理需要指定目标根目录。
4. 点击 **开始整理**（自动识别后执行）或 **仅扫描**（只生成结果，人工确认后再整理）。

---

## 使用流程

### 扫描与识别

- 扫描过程中，媒体库状态显示当前阶段：`正在探测` / `正在识别` / `正在整理`；
- 分组状态：`已识别`、`待确认`、`待补全`、`整理中`、`已整理`、`已跳过`、`整理失败`；
- 列表按 TMDB ID 分组，支持电影 / 剧集、状态筛选、搜索、排序和分页；
- 组内文件展示原文件名、新文件名、新目录、原目录，均可点击复制。

### 预览与执行

- 生成计划前会校验必要字段：标题、年份、季集、分辨率、编码、HDR、帧率、色深、音轨等；
- 缺字段的文件不会进入可执行计划，并汇总为失败 TXT；
- 冲突检测覆盖目标已存在、源文件缺失、路径不安全等情况；
- 确认后执行，操作写入 SQLite，可在历史中整批撤销。

### 撤销

- 历史页按批次查看操作；
- 撤销会反向执行改名 / 移动；
- 撤销后创建的空分类目录可能保留（不自动删除非空目录）。

---

## 模板与分类

### 两套模板

| 模板 | 默认值 |
| --- | --- |
| 原地文件名（电影） | `{title}.{year}.{source}.{resolution}.{video_codec_short}.{hdr}.{bit_depth_tag}.{fps_tag}.{audio}-{webSource}` |
| 原地文件名（剧集） | `{title}.{year}.{season_episode}.{source}.{resolution}.{video_codec_short}.{hdr}.{bit_depth_tag}.{fps_tag}.{audio}-{webSource}` |
| 整理文件名 | 同上，独立配置 |
| 电影目录 | `{title} ({year}) {tmdbid_tag_folder}` |
| 剧集目录 | `{title} ({year}) {tmdbid_tag_folder}` |
| 季目录 | `Season {season}` |

设置页提供常用字段和示例值，点击即可插入模板。

### 目录整理结构

```text
目标目录/
  电影/
    韩国电影/
    日本电影/
    港台电影/
    国产电影/
    欧美电影/
    印度电影/
    泰国电影/
    其他电影/
  电视剧/
    港台剧/
    国产剧/
    韩剧/
    日剧/
    欧美剧/
    其他剧/
  动漫/
    国漫/
    日漫/
    欧美动漫/
    其他动漫/
  综艺/
    节目文件夹直接放在这里
  纪录片/
    片名文件夹直接放在这里
```

五个一级分类：**电影 / 电视剧 / 动漫 / 综艺 / 纪录片**。其中动漫、综艺、纪录片不区分电影或剧集，统一归到各自的一级分类。

分类来自 TMDB 的 `genre id`、`genres`、`type`（剧集类型）、`origin_country`、`production_countries`、`original_language`，可在设置里关闭二级分类。优先使用 **genre id**（`16` 动画、`99` 纪录、`10764` 真人秀、`10767` 脱口秀），它与语言无关；`genres` 名称作为兜底，所以 zh-TW / ja-JP / en-US 都能正确识别。

判定规则（按优先级）：

1. 命中纪录（id 99 / 「纪录 / Documentary」）或 TV `type = Documentary` → **纪录片**（电影、剧集、动画纪录片都适用）；
2. 非纪录片命中动画（id 16 / 「动画 / Animation / Anime」）→ **动漫**，再按国家拆分：`CN / HK / TW` → 国漫，`JP` → 日漫，欧美 → 欧美动漫，其余 → 其他动漫；
3. 剧集命中真人秀 / 脱口秀（id 10764 / 10767 / 「真人秀 / 脱口秀 / 综艺 / Reality / Talk」）或 TV `type` 为 `Reality / Talk Show / Variety` → **综艺**；`Scripted + 喜剧 + 新闻` 的讽刺/小品节目（如 SNL）也归综艺；
4. 剧集 `type = News`（纯新闻节目，如新闻联播、60 Minutes）→ **其他剧**，避免混进国产剧 / 欧美剧；
5. 其余按 `media_type` 分成电影 / 电视剧，再按 `origin_country` 的顺序取第一个能识别的国家：
   - 电视剧 → 港台剧 / 国产剧 / 韩剧 / 日剧 / 欧美剧，其余 → 其他剧；
   - 电影 → 港台电影 / 国产电影 / 韩国电影 / 日本电影 / 欧美电影 / 印度电影 / 泰国电影，其余 → 其他电影；
6. `production_countries` 只在 `origin_country` 缺失时兜底，避免把 `US + CN` 合拍片因为 production 含 CN 而误判成国产；
7. 例外：粤语片（`original_language = cn`）且 production 含 HK / TW 时归到港台，覆盖 origin 写成 CN / US 的港产片；
8. 国家信息缺失时按 `original_language` 兜底（`zh-CN` / `en_US` 这类带地区的值也能识别）。

已知限制：TMDB 元数据缺失或类型标错的节目无法只靠规则判断。例如部分颁奖礼只有 `type = Scripted`、没有任何 genre，会被归到欧美剧/国产剧；这类可以在整理前手动改 TMDB 匹配，或整理后手动移动文件夹。

例如：

```text
黑衣人（origin US, production CN,US）        → 电影/欧美电影
让子弹飞（origin CN, production CN,HK, zh）  → 电影/国产电影
叶问（origin HK,CN, cn）                     → 电影/港台电影
徒手攀岩（genres 纪录, US）                  → 纪录片
和巴什尔跳华尔兹（genres 动画+纪录, IL/FR）  → 纪录片
秦时明月（genres 动画, CN）                  → 动漫/国漫
火影忍者（genres 动画, JP）                  → 动漫/日漫
瑞克和莫蒂（genres 动画, US）                → 动漫/欧美动漫
奖门人（genres 真人秀, type Reality, HK）    → 综艺
康熙来了（genres 脱口秀, type Talk Show, TW）→ 综艺
Running Man（genres 真人秀, KR）             → 综艺
舌尖上的中国（genres 纪录, type Documentary）→ 纪录片
地球脉动（genres 纪录, type Miniseries, GB） → 纪录片
守护解放西（genres 真人秀/纪录, CN）         → 纪录片
老友记（genres 喜剧, type Scripted, US）     → 电视剧/欧美剧
周六夜现场（type Scripted, 喜剧+新闻, US）   → 综艺
新闻联播（type News, CN）                    → 电视剧/其他剧
60 Minutes（type News, US）                  → 电视剧/其他剧
```

---

## 媒体探测说明

### 视频

- 分辨率以 `width × height` 为准，不信任文件名；1920×800 这类宽银幕归为 1080p；
- 帧率优先 `avg_frame_rate`，识别 23.976 / 24 / 25 / 29.97 / 50 / 59.94 / 60，并标注 CFR / VFR；
- 编码与位深：H.265（HEVC）、H.264（AVC）、AV1 等，8 / 10 / 12 bit，Profile / Level；
- HDR：Dolby Vision P5/P7/P8（含 BL/EL/RPU、兼容性）、HDR10、HDR10+、HLG、HDR Vivid；
- 色彩：primaries / transfer / matrix、Mastering Display、MaxCLL / MaxFALL。

### 音频

- TrueHD / Dolby Atmos、DTS-HD MA / DTS:X、DDP / DD、AAC、FLAC、ALAC、PCM、Opus；
- Audio Vivid（AVS3-P3 / `av3a`）：MediaInfo 轨道信息 + ffprobe `codec_tag` + 容器签名兜底；
- 声道布局、语言、码率、采样率、默认 / 强制轨；
- 自动选择最佳音轨，也可指定优先语言。

### 远程探测限制

CD2 远程探测通过 HTTP 流只运行 **ffprobe**，不读取远程 NFO / 海报，也不运行 MediaInfo；因此：

- 远程模式没有 MediaInfo 的 HDR Vivid / Audio Vivid 补充信息（仍会做 ffprobe + 多帧解码兜底）；
- 远程模式不处理 NFO / 海报等附属文件；
- 字幕不展示、不改名、不参与命名。

本地 / FUSE 探测会同时使用 MediaInfo 与 ffprobe，信息更完整。

---

## 数据、缓存与保留

- SQLite 使用 WAL 模式；
- 扫描任务、批次、操作、探测缓存默认保留 **90 天**，启动时清理过期数据；
- TMDB 缓存有独立过期时间；
- 探测缓存按「路径 + 文件大小 + mtime + 探测版本」命中；
- 升级镜像后如果探测逻辑变化，缓存键会失效并自动重新探测。

备份：

```bash
tar czf my-rename-data-$(date +%F).tar.gz data/
```

---

## 安全建议

- 不要把 `data/`、`.env` 提交到 Git；
- `data/config.json` 内含 TMDB Token 与 CD2 凭据，权限为 `0600`；
- 暴露到公网前必须设置 `WEB_PASSWORD`，并通过反向代理启用 HTTPS；
- 默认使用 host 网络时，`8099` 会直接监听宿主网卡，请用防火墙限制来源；
- 建议先使用「仅扫描」确认结果，再执行整理。

---

## API 概览

Web UI 使用同一套 HTTP API：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/healthz` | 健康检查、引擎版本 |
| GET | `/api/status` | 配置、媒体库、统计 |
| GET / PUT | `/api/settings` | 读取 / 保存设置 |
| POST | `/api/scan` | 启动媒体库扫描 |
| GET | `/api/jobs` | 任务列表 |
| GET | `/api/jobs/{id}` | 任务状态 |
| GET | `/api/jobs/{id}/partial` | 增量扫描结果 |
| POST | `/api/jobs/{id}/pause` / `resume` / `cancel` | 暂停 / 继续 / 中断 |
| POST | `/api/groups/apply` | 按分组直接整理 |
| POST | `/api/probe` | 单文件或目录探测 |
| POST | `/api/plan` / `/api/apply` | 生成计划 / 执行计划 |
| GET | `/api/history` | 操作历史 |
| POST | `/api/history/{batch_id}/undo` | 撤销批次 |
| GET | `/api/tmdb/search` / `lookup` | TMDB 搜索 / 详情 |
| GET | `/api/tmdb/image` | TMDB 图片代理（仅允许小尺寸） |
| GET | `/api/cd2/browse` | 浏览 CD2 目录 |
| POST | `/api/cd2/test` | 测试 CD2 连接 |
| POST | `/api/cache/clear` | 清空探测 / TMDB 缓存 |

---

## 开发

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 运行
DATA_DIR="$PWD/data" uvicorn app.main:app --reload --port 8099

# 测试
pytest -q
```

前端没有构建步骤，修改 `app/web/` 下文件后刷新页面即可。

### 目录结构

```text
app/
  main.py            FastAPI 入口、API、扫描任务编排
  config.py          设置模型与环境变量
  scanner.py         目录枚举、探测、匹配、流式扫描
  tmdb.py            TMDB 搜索 / 详情 / 缓存
  renamer.py         命名、整理计划、执行、撤销
  probe/             ffprobe / MediaInfo / HDR 深度探测
  db.py              SQLite（任务、历史、缓存）
  jobs.py            任务线程与状态
  web/               index.html / app.js / style.css
docker/
  entrypoint.sh      PUID/PGID、启动 uvicorn
docker-compose.yml        本地构建
docker-compose.hub.yml    拉取 Docker Hub 镜像
tests/               单元测试
```

---

## 已知限制

- Docker 使用 host 网络，macOS / Windows 的 Docker Desktop 不支持，请本地运行；
- 远程 CD2 探测只用 ffprobe，MediaInfo / NFO / 海报处理仅限本地探测；
- 字幕不处理；
- 撤销后创建的空分类目录可能保留；
- 目录整理依赖 TMDB 分类信息，TMDB 缺失时会归入「其他」分类；
- 需要 CD2 在线；CD2 掉线时远程探测会失败并按退避策略重试。

---

## 常见问题

**Q：CD2 测试连接失败？**
A：确认 CD2 地址、端口（默认 `19798`）、用户名 / 密码或 Token；Docker host 网络下 CD2 在本机时使用 `http://127.0.0.1:19798`。

**Q：TMDB 能连但海报不显示？**
A：TMDB API 与图片域名不同，代理需要同时覆盖两者；在设置页分别查看 API / 图片连通性。

**Q：扫描很慢？**
A：默认串行探测并带扫描间隔，避免触发 CD2 / 115 限流；可在设置页调整并发和间隔。

**Q：HDR Vivid / Audio Vivid 识别不到？**
A：确认 MediaInfo ≥ 26.10、FFmpeg 版本足够新；本地环境版本通常低于 Docker 镜像。

**Q：端口被占用？**
A：修改 `.env` 里的 `PORT`；host 网络下不能使用 `ports` 映射。

**Q：容器启动后 data 目录没有权限？**
A：把 `PUID` / `PGID` 改成 `id` 输出的当前用户；`./data` 需要可写。
