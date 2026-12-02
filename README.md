# my-rename

面向 CloudDrive2 + 115 / 123 网盘的影视整理工具：直接读取 CD2 目录，ffprobe / MediaInfo 探测码流，TMDB 匹配片名，按电影、电视剧、动漫、综艺、纪录片自动改名和归档。**不下载、不重新上传、不转码**。

![概览](screenshots/01-dashboard.png)

## 目录

- [功能](#功能)
- [页面预览](#页面预览)
- [工作原理](#工作原理)
- [快速开始](#快速开始)
- [首次配置](#首次配置)
- [使用流程](#使用流程)
- [分类规则](#分类规则)
- [命名模板](#命名模板)
- [探测与预览](#探测与预览)
- [数据与缓存](#数据与缓存)
- [安全建议](#安全建议)
- [API 概览](#api-概览)
- [开发与测试](#开发与测试)
- [常见问题](#常见问题)
- [已知限制](#已知限制)

## 功能

| 能力 | 说明 |
| --- | --- |
| CD2 原生 API | `GetSubFiles` 列目录、`GetDownloadUrlPath` 取流、`RenameFile` / `MoveFile` / `CreateFolder` 执行整理 |
| TMDB 匹配 | 电影 / 剧集搜索，中英文标题、年份、类型、热度综合打分；支持手动改匹配、按 TMDB ID 精确匹配 |
| 双模式 | 原地重命名（只改文件名）与目录整理（按分类创建目录并移动） |
| 双模板集 | 原地模板与目录整理模板完全独立，都在设置页编辑 |
| 五大分类 | 电影 / 电视剧 / 动漫 / 综艺 / 纪录片；电视剧再分港台剧、国产剧、韩剧、日剧、欧美剧、其他剧 |
| 深度探测 | ffprobe + MediaInfo 双引擎；本地探测额外解码多帧，识别 HDR Vivid、HDR10+、Dolby Vision |
| HDR / 音轨 | Dolby Vision P5/P7/P8、HDR10、HDR10+、HLG、HDR Vivid；Atmos、DTS:X、Audio Vivid 等 |
| 多媒体库 | 每个媒体库独立任务，并行组数可配置（默认 5，最大 10）；超出上限自动排队，支持单库/全局暂停与继续、排队位置和 ETA |
| 探测 / 整理分离 | 有界并发探测（CD2 与本地）；全局探测上限默认 8，整理串行执行，避免并发写坏目录 |
| 安全执行 | 手动整理先预览、字段校验、冲突检测；自动整理仅执行完整且高置信/已确认的分组，低置信度、冲突及超大批次留待确认 |
| 崩溃恢复 | 每个外部写入前记录操作，完成后立即落库；重启时对账中断批次；容器停止宽限 120 秒 |
| 手动整理 | 扫描完成后按组「整理本组」预览执行；勾选多个文件可「整理选中」 |
| Web UI | 媒体库分组列表、海报、搜索、状态筛选、剧集季数、点击复制；「探测 / 预览」卡片支持单文件探测与整理路径预览；设置页分 TMDB / 探测 / 扫描 / 模板四个页签；手机 / 平板自适应 |
| 访问控制 | 可选 HTTP Basic 登录；默认只监听本机 / 局域网 |

## 页面预览

### 概览

![概览](screenshots/01-dashboard.png)

### 媒体库：电影

![媒体库-电影](screenshots/02-scan.png)

### 媒体库：电视剧 / 动漫 / 综艺 / 纪录片

![媒体库-电视剧](screenshots/03-scan-tv.png)

### TMDB 匹配

![TMDB 匹配](screenshots/04-match.png)

### 媒体信息

![媒体信息](screenshots/05-media.png)

### 探测 / 预览（原「媒体探测」页，已并入媒体库页）

![整理预览](screenshots/10-plan-preview.png)

### 设置（分页签）

![设置](screenshots/06-settings.png)

![探测与音频页签](screenshots/06b-settings-probe.png)

### 手机端

<img src="screenshots/08-mobile.png" width="360" alt="手机端">

## 工作原理

```text
CD2 目录
  │  GetSubFiles 流式枚举
  ▼
视频文件
  │  GetDownloadUrlPath → HTTP 流
  ▼
ffprobe / MediaInfo 探测
  │  分辨率、编码、帧率、HDR、音轨
  ▼
TMDB 匹配
  │  标题 + 年份 + 类型打分；genre id 驱动分类
  ▼
生成改名 / 整理计划
  │  字段校验、目标冲突检测、目录预创建
  ▼
预览 → 确认 → CD2 RenameFile / MoveFile
  │
  ▼
SQLite 批次历史（操作记录）
```

命名所需字段只来自 **TMDB** 与 **ffprobe / MediaInfo**。文件名仅用于搜索 TMDB、识别季集和片源提示，不会兜底进入新名称。

## 快速开始

### 方式一：docker-compose.yml（推荐）

适合 NAS 上已经运行 CloudDrive2 的场景。只挂载 CD2 的 FUSE 目录，不启动 CD2 本体；扫描、探测、改名全部走 CD2 API。

**环境要求**

- 已安装 Docker / Docker Compose；
- NAS 上已有可用的 CloudDrive2；
- 可选：把 CD2 的 CloudNAS 目录挂进容器（启用本地 MediaInfo / NFO / 海报处理）。

**启动**

```bash
git clone https://github.com/WyattYiu/my-rename.git
cd my-rename
cp .env.example .env
# 按需修改 .env：PUID / PGID、WEB_PASSWORD、TMDB_TOKEN、CD2_URL
docker compose up -d --build
```

打开 `http://NAS_IP:8099`。

`docker-compose.yml` 关键配置：

```yaml
services:
  my-rename:
    build: .
    image: ${MYRENAME_IMAGE:-wyattyiu/my-rename:1.4.2}
    container_name: my-rename
    restart: unless-stopped
    network_mode: host
    environment:
      TZ: Asia/Shanghai
      PORT: "8099"
      CD2_URL: ${CD2_URL:-http://127.0.0.1:19798}
      PUID: "1000"
      PGID: "10"
      UMASK: "002"
      # WEB_USERNAME: "admin"
      # WEB_PASSWORD: "换成你的强密码"
      # TMDB_TOKEN: ""
    volumes:
      - ./data:/data
      # 可选：挂载 CloudNAS 后启用本地 MediaInfo / NFO / 海报
      # - /volume1/docker/cd2/CloudNAS:/cloud:rslave
```

> `network_mode: host` 与 `ports` **不能同时使用**，否则会报
> `Port mapping is incompatible with network_mode: host`。host 网络下容器直接占用宿主 `8099`，不需要端口映射。
>
> 如果必须使用 `ports`，请删除 `network_mode: host`，改用桥接网络；此时 `CD2_URL` 要指向宿主机地址（Linux 用宿主机 IP，macOS / Windows 可用 `host.docker.internal`）。

`./data:/data` 必须保留，配置、数据库、历史都在里面。

**使用已发布镜像**

```bash
docker compose -f docker-compose.hub.yml pull
docker compose -f docker-compose.hub.yml up -d
```

镜像：

```text
wyattyiu/my-rename:1.4.2
wyattyiu/my-rename:latest
```

**更新**

源码构建：

```bash
git pull
docker compose up -d --build
```

镜像方式：

```bash
docker compose -f docker-compose.hub.yml pull
docker compose -f docker-compose.hub.yml up -d
```

**数据目录**

```text
data/config.json      # 设置、TMDB Token、CD2 连接信息、模板
data/my-rename.db     # 任务、批次、操作历史、探测缓存
```

迁移或备份时复制整个 `data/` 即可。

**常用环境变量**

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
| `WEB_USERNAME` / `WEB_PASSWORD` | `admin` / 空 | 设置密码后启用 HTTP Basic 登录 |
| `DEEP_HDR` | `always` | 动态 HDR 解码策略：`always` / `auto` / `off`；`always` 对每个文件都做一次动态 HDR 解码确认（精度优先），`auto` 只在转移特性提示可能存在 HDR10+ / HDR Vivid 时才解码 |
| `AUDIO_PREFER_LANG` | 空 | 优先音轨语言，如 `zh` |
| `MYRENAME_ROOTS` | 空 | 媒体库列表；JSON 数组或 `名称=路径;名称=路径` |
| `MYRENAME_GLOBAL_PROBE_LIMIT` | `8` | 所有扫描、预览和单文件探测共享的进程上限，避免多库并发压垮 CD2 |
| `LOG_LEVEL` | `INFO` | 日志级别 |

环境变量在启动时覆盖 `config.json` 中的同名字段。

### 方式二：本地运行

适合 Mac / Windows / Linux 本机调试，或没有 Docker 的环境。

**依赖**

- Python **3.12+**
- FFmpeg / ffprobe（建议 **6.1+**）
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

> Ubuntu 24.04 自带的 MediaInfo 较旧。需要完整的 HDR Vivid / Audio Vivid 识别时，建议使用 Docker 镜像，或从 MediaArea 安装 26.10 的 deb 包。

**安装与启动**

```bash
git clone https://github.com/WyattYiu/my-rename.git
cd my-rename

python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt

DATA_DIR="$PWD/data" uvicorn app.main:app --host 0.0.0.0 --port 8099
```

打开 `http://127.0.0.1:8099`。

如果 CD2 在另一台机器上：

```bash
CD2_URL="http://192.168.1.10:19798" \
DATA_DIR="$PWD/data" \
uvicorn app.main:app --host 0.0.0.0 --port 8099
```

也可以启动后在「CD2 助手」页修改。

**本地运行与 Docker 的差异**

| 项目 | Docker | 本地 |
| --- | --- | --- |
| MediaInfo | 固定 26.10 | 取决于系统安装版本 |
| FFmpeg | Ubuntu 24.04 仓库版本（6.1） | 取决于系统安装版本 |
| 网络 | `network_mode: host` | 直接监听宿主端口 |
| 数据目录 | 容器 `/data`，映射到 `./data` | `DATA_DIR` 指向的目录 |
| HDR Vivid / Audio Vivid | 开箱即用 | 需要较新的 MediaInfo / FFmpeg |

## 首次配置

1. **TMDB**：设置 → TMDB，填入 v4 Read Access Token（推荐）或 v3 API Key，点「测试连接」。
2. **CD2**：CD2 助手 → 填地址、用户名、密码，点「测试连接」。
3. **添加媒体库**：媒体库 → 选择目录，从 CD2 网盘逐级浏览并勾选目录；每个目录会成为独立媒体库。
4. **选择整理方式**：原地重命名或目录整理；目录整理需要为每个媒体库选择目标目录。
5. **先扫描**：建议先点「仅扫描」，确认 TMDB 匹配、探测字段和分类路径，再执行整理。

## 使用流程

### 扫描与识别

- 每个媒体库独立任务；「同时扫描的媒体库数」控制并行数量（默认 5，最大 10）；
- 原「媒体探测」页已并入媒体库页顶部的「探测 / 预览」折叠卡片：单文件探测、目录整理模式与目标目录选择、整理最终路径预览（不会执行改名）；
- 「整理方式」的标签和下拉框紧挨在一起，移动端不会再被推到卡片最右侧；
- 整理方式、状态、排序、类型、语言等下拉框统一使用页面深色菜单，不再弹出系统原生选择框；
- 「并发探测数（每库）」控制每个库同时提交的文件数，CD2 原生扫描同样生效；所有媒体库共享全局探测许可（默认 8，可用 `MYRENAME_GLOBAL_PROBE_LIMIT` 调整），达到上限后排队，避免多库并行时探测进程叠加；TMDB 匹配与分组在消费线程按顺序串行；整理阶段由全局锁串行执行，重命名 / 迁移始终单线程；
- 「网盘限速间隔」是 CD2 的限流节奏；并发大于 1 时按「间隔 ÷ 并发」提交；探测缓存命中的文件不会读取流，也不占用限流间隔；
- 扫描时按目录流式返回结果，电影 / 电视剧 / 动漫 / 综艺 / 纪录片分组展示；剧集分组显示「N 季 · M 个文件」，展开后按季查看；
- 每个媒体库有「扫描识别中 / 待处理 / 已整理」三个状态页签：
  - 扫描识别中：本次扫描还在探测 / 识别、尚未完成的分组；未完成时分组显示「探测中」，不会提前显示「已识别」；
  - 待处理：已识别待整理、缺字段、待确认、整理中或整理失败的分组；
  - 已整理：已完成或自动跳过的分组，保留在列表里只读；
- 一级分类页签：全部 / 电影 / 电视剧 / 动漫 / 综艺 / 纪录片，默认「全部」；页签数字是「组」数；
- 选择「全部」时状态页签统计全库分组；选择具体分类时只统计该分类；
- 「结果」汇总跟随当前状态 / 分类 / 搜索，例如「结果 2 个文件 / 已匹配 2 个文件」；扫描进度显示「已处理 X / Y 个文件」，避免把「组」和「文件」混在一起；
- 扫描中媒体库状态会显示当前正在探测的文件名，便于确认当前处理到哪个文件；
- 分组徽标在「探测中 / 整理中」时显示组内进度，例如「探测中 10/24」「整理中 3/24」；鼠标悬停可查看当前文件；
- 支持按标题 / TMDB ID 搜索、按状态筛选、按时间或名称排序；「全选本页」只选当前媒体库当前页可整理的分组；
- 勾选后页面底部会出现浮动操作条，显示「已选 N 个文件 · M 组」，可直接「整理选中」，不需要回到页头。

### 匹配与确认

- 自动匹配失败的分组会进入「待处理」；
- 可以按 TMDB ID 精确匹配，也可以搜索片名后手动选择；
- 手动匹配和补全的字段以 SQLite 为主存储，可跨设备、跨浏览器同步；本机浏览器缓存作为离线兜底（整理成功后自动清除）；
- 手动匹配还会按标题、年份和媒体类型记忆 TMDB ID 别名，后续扫描自动复用；整剧保存后不会自动勾选未选中的分组，已有选择保持不变；
- 支持整剧匹配、单季匹配、单文件匹配；
- 整剧、整季、单版本和单文件匹配均可补全片源、分辨率、视频编码、HDR、色深、帧率、音频等字段；批量保存只合并本次修改的字段，其他版本已有值保持不变；
- 同一季存在多个版本时，按「季 → 版本子组 → 文件」展示，可分别勾选、匹配和补全；
- 扫描中整剧/单季编辑不会立刻移动文件：先记下字段，等整组识别完再统一整理；单文件编辑仍只作用于该文件，已结束的组立即整理。

### 预览与执行

- 扫描完成后，分组上点「整理本组」可先在不修改 TMDB 匹配的前提下补全必要字段，再生成计划；勾选后点「整理选中」可直接生成计划。预览展示当前名称 → 新名称 / 目标目录、冲突状态；
- 「整理本组」和「整理选中」都会先打开统一预览；多组时逐组生成计划并合并展示，不会逐组直接执行；
- 计划本身就是只读预览，不会对云盘做任何修改；勾选确认后可直接执行，不需要先点二次预览；需要再次核对时可点「预览（不改盘）」；
- 多组执行时逐组串行整理，每组完成后更新为「已整理」；
- 每一步写入 SQLite（批次记录保留在数据库中，当前界面未提供撤销入口）；
- 整理后的失败弹窗和失败 TXT 只包含本次扫描 / 当前批次的失败项，不会累加其他媒体库或历史任务；
- 目录整理成功后默认清理空源目录，可在设置里关闭「整理后清理空源目录」；撤销时会还原文件并清理本次创建的空目标目录。

### 中断后重新整理

- 点「中断」后，该媒体库会标记为需要重新扫描；
- 下一次「整理 / 仅扫描」会先清空该媒体库的旧扫描任务、旧结果和探测缓存（数据库），再跳过 CD2 目录缓存重新扫描，不会保留已中断任务的无效历史；
- 只清理当前媒体库，其他媒体库的结果不受影响；
- 标记保存在浏览器 localStorage，刷新页面后仍有效；扫描成功启动后自动清除。

### 删除媒体库

- 从扫描列表删除媒体库时，会清理该库的扫描任务记录、旧结果和探测缓存；
- 不会删除云盘文件，整理批次记录保留在数据库中；
- 媒体库正在扫描时不能直接删除，需要先点「中断」。

### 重新探测

分组或文件旁的「重新探测」会重新读取 CD2 流并刷新媒体信息。远程探测可能需要几十秒，界面会显示「探测中…」、逐文件进度和失败原因。永久错误（如文件不存在）不参与媒体库或整组批量重试，但仍可在单文件上手动重探；临时错误和限流错误可从待处理筛选中集中重试。

## 分类规则

五个一级分类：**电影 / 电视剧 / 动漫 / 综艺 / 纪录片**。其中动漫、综艺、纪录片不区分电影或剧集，统一归到各自的一级分类。

```text
目标目录/
  电影/
    韩国电影 / 日本电影 / 港台电影 / 国产电影 / 欧美电影 / 印度电影 / 泰国电影 / 其他电影
  电视剧/
    港台剧 / 国产剧 / 韩剧 / 日剧 / 欧美剧 / 其他剧
  动漫/
    国漫 / 日漫 / 欧美动漫 / 其他动漫
  综艺/
    节目文件夹直接放在这里
  纪录片/
    片名文件夹直接放在这里
```

分类优先使用 TMDB 的 **genre id**（`16` 动画、`99` 纪录、`10764` 真人秀、`10767` 脱口秀），它与语言无关；`genres` 名称作为兜底，所以 zh-TW / ja-JP / en-US 都能正确识别。

判定规则（按优先级）：

1. 命中纪录（id 99 / 「纪录 / Documentary」）或 TV `type = Documentary` → **纪录片**（电影、剧集、动画纪录片都适用）；
2. 非纪录片命中动画（id 16 / 「动画 / Animation / Anime」）→ **动漫**，再按国家拆分：`CN / HK / TW / MO` → 国漫，`JP` → 日漫，欧美 → 欧美动漫，其余 → 其他动漫；
3. 电影或剧集命中真人秀 / 脱口秀（id 10764 / 10767 / 「真人秀 / 脱口秀 / 综艺 / Reality / Talk」）、TV `type` 为 `Reality / Talk Show / Variety`，或「喜剧 + TMDB keyword `stand-up comedy`」→ **综艺**（含综艺电影 / 脱口秀电影）；`Scripted + 喜剧 + 新闻` 的讽刺/小品节目（如 SNL）也归综艺；
4. 剧集 `type = News`（纯新闻节目，如新闻联播、60 Minutes）→ **其他剧**，避免混进国产剧 / 欧美剧；
5. 其余按 `media_type` 分成电影 / 电视剧，再按 `origin_country` 的顺序取第一个能识别的国家：
   - 电视剧 → 港台剧（含澳门）/ 国产剧 / 韩剧 / 日剧 / 欧美剧，其余 → 其他剧；
   - 电影 → 港台电影（含澳门）/ 国产电影 / 韩国电影 / 日本电影 / 欧美电影 / 印度电影 / 泰国电影，其余 → 其他电影；
6. `production_countries` 只在 `origin_country` 缺失时兜底，避免把 `US + CN` 合拍片因为 production 含 CN 而误判成国产；
7. 例外：粤语片（`original_language = cn`）且 production 含 HK / TW / MO 时归到港台，覆盖 origin 写成 CN / US 的港产片；
8. 国家信息缺失时按 `original_language` 兜底（`zh-CN` / `en_US` 这类带地区的值也能识别）。

例如：

```text
黑衣人（origin US, production CN,US）        → 电影/欧美电影
让子弹飞（origin CN, production CN,HK, zh）  → 电影/国产电影
叶问（origin HK,CN, cn）                     → 电影/港台电影
澳门风云（origin MO）                        → 电影/港台电影
徒手攀岩（genres 纪录, US）                  → 纪录片
和巴什尔跳华尔兹（genres 动画+纪录, IL/FR）  → 纪录片
秦时明月（genres 动画, CN）                  → 动漫/国漫
火影忍者（genres 动画, JP）                  → 动漫/日漫
瑞克和莫蒂（genres 动画, US）                → 动漫/欧美动漫
奖门人（genres 真人秀, type Reality, HK）    → 综艺
康熙来了（genres 脱口秀, type Talk Show, TW）→ 综艺
Running Man（genres 真人秀, KR）             → 综艺
爸爸去哪儿大电影（genres 真人秀, CN）        → 综艺
舌尖上的中国（genres 纪录, type Documentary）→ 纪录片
地球脉动（genres 纪录, type Miniseries, GB） → 纪录片
守护解放西（genres 真人秀/纪录, CN）         → 纪录片
老友记（genres 喜剧, type Scripted, US）     → 电视剧/欧美剧
周六夜现场（type Scripted, 喜剧+新闻, US）   → 综艺
新闻联播（type News, CN）                    → 电视剧/其他剧
60 Minutes（type News, US）                  → 电视剧/其他剧
```

![分类路径](screenshots/07-categories.png)

## 命名模板

原地重命名和目录整理各有一套独立模板，互不影响。设置页「命名模板」页签提供字段库和实时样例。

| 模板 | 默认值 |
| --- | --- |
| 原地文件名（电影） | `{title}.{year}.{source}.{resolution}.{video_codec_short}.{hdr}.{bit_depth_tag}.{fps_tag}.{audio}-{webSource}` |
| 原地文件名（电视剧） | `{title}.{year}.{season_episode}.{source}.{resolution}.{video_codec_short}.{hdr}.{bit_depth_tag}.{fps_tag}.{audio}-{webSource}` |
| 整理文件名 | 同上，独立配置 |
| 电影目录 | `{title} ({year}) {tmdbid_tag_folder}` |
| 电视剧目录 | `{title} ({year}) {tmdbid_tag_folder}` |
| 季目录 | `Season {season}` |

常用字段：

| 字段 | 示例 | 来源 |
| --- | --- | --- |
| `{title}` / `{year}` | 流浪地球2 / 2023 | TMDB |
| `{season_episode}` | S01E03 | 文件名解析 |
| `{source}` | BluRay Remux / WEB-DL | 文件名解析（仅展示 + 模板可选） |
| `{resolution}` | 2160p | ffprobe |
| `{video_codec_short}` | H.265 | ffprobe / MediaInfo |
| `{hdr}` | DV P8.HDR10 / HDR10 / SDR | ffprobe / MediaInfo / 深度解码 |
| `{bit_depth_tag}` | 10bit | ffprobe |
| `{fps_tag}` | 24fps | ffprobe |
| `{audio}` | TrueHD7.1.Atmos | ffprobe / MediaInfo |
| `{webSource}` | Netflix / iQIYI | TMDB networks |

方括号 `[...]` 是可选段，空值会自动省略；`{season:02d}` 可以补零。

## 探测与预览

原独立「媒体探测」页已并入媒体库页顶部的「探测 / 预览」折叠卡片。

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

- 远程读取上限由设置页「探测与音频」页签的「网盘探测读取量」控制（默认 24MB，全局设置，作用于所有媒体库扫描、单文件探测与整理预览，保存后立即生效）；越小越省流量、对网盘限流越友好；moov 在文件尾部的 MP4 如探测失败可适当调大；
- 远程模式没有 MediaInfo 的 HDR Vivid / Audio Vivid 补充信息（仍会做 ffprobe + 多帧解码兜底）；
- 远程模式不处理 NFO / 海报等附属文件；
- 字幕不展示、不改名、不参与命名。

本地 / FUSE 探测会同时使用 MediaInfo 与 ffprobe，信息更完整。

## 数据与缓存

- SQLite 使用 WAL 模式；
- 任务、批次、操作、探测缓存默认保留 **90 天**，启动时清理过期数据；
- TMDB 缓存有独立过期时间；
- 探测缓存按「路径 + 文件大小 + mtime + 探测版本」命中；
- 升级镜像后如果探测逻辑变化，缓存键会失效并自动重新探测；
- 路径匹配规则和 TMDB 别名保存在 SQLite，可跨设备同步；
- 每个实际整理操作都会写入 SQLite；服务异常重启会对账中断批次并保留可继续撤销的记录，扫描等待队列会自动恢复。

备份：

```bash
tar czf my-rename-data-$(date +%F).tar.gz data/
```

## 安全建议

- 不要把 `data/`、`.env` 提交到 Git；
- `data/config.json` 内含 TMDB Token 与 CD2 凭据，权限为 `0600`；
- 暴露到公网前必须设置 `WEB_PASSWORD`，并通过反向代理启用 HTTPS；
- host 网络下 `8099` 会直接监听宿主网卡，请用防火墙限制来源；
- 建议先「仅扫描」确认结果，再执行整理。

## API 概览

Web UI 使用同一套 HTTP API：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/healthz` | 健康检查、引擎版本 |
| GET | `/api/status` | 配置、媒体库、统计 |
| GET / PUT | `/api/settings` | 读取 / 保存设置 |
| GET / PUT | `/api/overrides` | 跨设备读取 / 保存路径匹配规则 |
| POST | `/api/scan` | 启动媒体库扫描 |
| GET | `/api/jobs` | 任务列表 |
| GET | `/api/jobs/{id}` | 任务状态 |
| GET | `/api/jobs/{id}/partial` | 增量扫描结果 |
| POST | `/api/jobs/{id}/pause` / `resume` / `cancel` | 暂停 / 继续 / 中断 |
| POST | `/api/jobs/pause-all` / `resume-all` | 全局暂停 / 继续任务调度 |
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

## 开发与测试

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 运行
DATA_DIR="$PWD/data" uvicorn app.main:app --reload --port 8099

# 测试
pytest -q
node --test tests/web_regressions.test.js
```

前端没有构建步骤，修改 `app/web/` 下文件后刷新页面即可。

### 发布流程（发版必读，四步缺一不可）

> ⚠️ 构建/推送 Docker 镜像 ≠ 发布。历史上曾因只推镜像、不打 tag，导致
> GitHub Releases 断档（1.4.0 起停止更新）。每次发版必须走完以下四步：

```bash
# ① 版本号：app/__init__.py __version__ + docker-compose*.yml + README.md 镜像标签
#    提交：「发布 X.Y.Z：版本号与镜像标签更新」

# ② 打 tag 并推送（Release 由 tag 触发，漏 tag = 不发布）
git tag vX.Y.Z && git push origin vX.Y.Z

# ③ 构建 linux/amd64 镜像并推送（Apple Silicon 构建机必须用 buildx；
#    Dockerfile 精简 ffprobe 仅 amd64 分支生效，普通 docker build 会推出 arm64 全量 ffmpeg）
docker buildx build --builder myrename-builder --platform linux/amd64 \
  -t wyattyiu/my-rename:X.Y.Z -t wyattyiu/my-rename:latest --push .

# ④ 创建 GitHub Release（changelog），并校验 release/tag 与镜像 digest 对应
gh release create vX.Y.Z --title "vX.Y.Z" --latest --notes "..."
```

校验三件套一致：`git rev-parse vX.Y.Z`（tag 指向的提交）、
`docker buildx imagetools inspect wyattyiu/my-rename:X.Y.Z`（镜像 digest）、
页头显示的版本号。三者对应同一份代码才算发布完成。

### 目录结构

```text
app/
  main.py            FastAPI 入口、API、扫描任务编排
  config.py          设置模型与环境变量
  scanner.py         目录枚举、探测、匹配、流式扫描
  tmdb.py            TMDB 搜索 / 详情 / 缓存
  renamer.py         命名、分类、整理计划、执行、撤销
  probe/             ffprobe / MediaInfo / HDR 深度探测
  db.py              SQLite（任务、历史、缓存）
  jobs.py            任务线程与状态
  web/               index.html / app.js / style.css
docker/
  entrypoint.sh      PUID/PGID、启动 uvicorn
docker-compose.yml        本地构建
docker-compose.hub.yml    拉取 Docker Hub 镜像
tests/               单元测试
screenshots/         README 页面截图
```

## 常见问题

**扫描很慢？**

远程探测需要读取文件头，115 还可能限流。可以适当调大「网盘限速间隔」和「每批暂停」，或先用「快速」模式只看文件名匹配。

**重新探测点了没反应？**

远程探测可能需要几十秒。从 0.3.19 起，重新探测会立即显示「探测中…」、逐文件进度和真实失败原因；如果长时间不结束，请查看后台日志中的 CD2 / ffprobe 错误。

**分类不对？**

先确认 TMDB 匹配是否正确；分类优先使用 TMDB genre id 和 type。TMDB 元数据缺失的节目（例如部分颁奖礼）可能只能归到国家分类，可以手动改匹配或整理后移动文件夹。

**compose 启动报端口错误？**

`network_mode: host` 和 `ports` 不能同时存在。使用 host 网络时删除 `ports`。

**媒体库显示在线但没有容量？**

CD2 原生模式下容量由 CD2 管理，页面只显示在线状态；本地挂载模式才会显示磁盘容量。

## 已知限制

- Docker 使用 host 网络，macOS / Windows 的 Docker Desktop 不支持，请本地运行；
- 远程 CD2 探测只用 ffprobe，MediaInfo / NFO / 海报处理仅限本地探测；
- 字幕不处理；
- 115 可能对高频读取限流，扫描间隔不宜过小；
- TMDB 元数据缺失或类型标错时，分类可能不准确；例如部分颁奖礼只有 `type = Scripted`、没有任何 genre，国产综艺大电影通常只标「喜剧 / 家庭」，都会被归到电影 / 电视剧分类；
- 分类规则基于 TMDB 与探测结果，不对文件名做兜底推断。

---

如果这个项目对你有帮助，欢迎 Star。问题与建议请提 [Issue](https://github.com/WyattYiu/my-rename/issues)。
