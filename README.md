# 热梗雷达（hotmeme）

每天 08:00 自动抓取 **百度 / B站 / 微博 / 小红书** 的热榜与新词，用 **HanLP 做语义分词**，保留新词/热词及其抓取语境；每日热词每个补 5 条用例，每周一汇总为候选热梗并补 10–20 条用例。所有用例都用 **HanLP 标注情感极性**。**每周只有一个 Excel 文件**，每天更新、周一收尾。

> 适合做内容选题、舆情观察、社媒运营的同学自用。请控制频率、遵守各平台条款，不要用于商业采集或大规模爬取。

## 效果预览

![周报概览](docs/01_概览.png)

![热梗用例](docs/02_用例.png)

示例文件：[docs/sample_report.xlsx](docs/sample_report.xlsx)（2026-W48 完整周报：7 条候选热梗、196 条用例）

最新每日表：[docs/热梗周报_2026-W49.xlsx](docs/热梗周报_2026-W49.xlsx)（2026-11-30，LLM 分词后 12 个候选，含抓取上下文）

---

## 1. 它每天/每周做什么

| 时间 | 动作 | 产出 |
| --- | --- | --- |
| 每天 08:00 | 四平台采集 → HanLP 分词 → 保留新词/热词及语境 → 候选词补 **5 条用例** + HanLP 情感 → 刷新当周表格 | `exports/热梗周报_YYYY-Www.xlsx`（同一周只有一个文件） |
| 每周一 08:20 | 汇总**上一周** → 候选热梗补 **10–20 条用例** + HanLP 情感 → 覆盖为最终版 | 同一个周文件，状态变为“周度汇总” |

> 周一到周日每天更新的是“候选热词”；周一的“热词汇总”会补齐用例并定稿。所以周中打开表格时，用例数为 0 是正常的。

Excel 共 5 个工作表：

1. **概览**：周期、更新时间、数据量、Top10 热梗与类型，并标明“每日更新中”或“周度汇总”
2. **候选热梗**：排名、得分、词频、覆盖内容数、平台数、新词度、热度增幅、用例数、示例标题，以及每个词的**抓取上下文**
3. **词条上下文**：每个候选词对应的原始抓取内容（平台、日期、标题、摘要、链接）
4. **热梗用例**：每日 5 条 / 周一 10–20 条，含来源、标题、摘要、**HanLP 情感极性**、链接、作者、时间
5. **每日新词**：HanLP 保留的全部新词/热词及其原始语境（不只候选）
6. **每日热词**：采集当天各平台的高频词
7. **抓取日志**：每个平台的成功/失败、条数、耗时、错误

---

## 2. 环境要求

- Windows 10/11（定时任务安装脚本为 PowerShell；也支持 Linux/macOS 用 `serve` 常驻）
- Python **3.10+**（本机已在 3.14 验证）
- 可访问百度、B站、今日热榜、必应/360 的网络

已安装依赖（本机已具备，无需重复安装）：

```powershell
pip install -r requirements.txt
```

依赖：`requests`、`PyYAML`、`jieba`、`openpyxl`、`APScheduler`、`beautifulsoup4`、`lxml`。

---

## 3. 快速开始

```powershell
cd D:\current\srtp\hotmeme

# 1) 采集 + 刷新本周候选表（约 1 分钟）
python -m hotmeme daily

# 2) 立即补齐本周用例、生成周度汇总（可选，约 3–6 分钟）
python -m hotmeme weekly --this-week

# 3) 查看状态
python -m hotmeme status
```

生成的表格在 `exports\热梗周报_2026-W49.xlsx`，**一周只有一个文件**，每天运行 `daily` 都会覆盖更新它。

### 常用命令

```powershell
# 只抓指定平台
python -m hotmeme collect --platforms baidu,bilibili

# 汇总上一周（默认行为，适合周一自动任务）
python -m hotmeme weekly

# 指定某一周
python -m hotmeme weekly --week 2026-W47

# 只出候选表，不检索用例（快速预览）
python -m hotmeme weekly --this-week --no-examples

# 只处理前 5 条热梗、每条最多 25 条用例
python -m hotmeme weekly --this-week --top 5 --max-examples 25
```

---

## 4. 每天 08:00 自动运行

### 方式 A：Windows 计划任务（推荐，电脑重启也不丢）

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\install_tasks.ps1
```

会注册两个任务：

- `HotMeme-Daily`：每天 08:00 执行 `pythonw -m hotmeme daily`（采集 + 刷新当周候选表）
- `HotMeme-Weekly`：每周一 08:20 执行 `pythonw -m hotmeme weekly`（汇总上一周 + 补齐用例）

任务使用 **pythonw 无控制台运行**，避免电脑睡眠唤醒时被系统以 Ctrl+C 终止；开启了 **错过时间后尽快补跑**（`StartWhenAvailable`）。日志统一在 `logs\hotmeme.log`（UTF-8）。

> 如果 08:00 电脑在睡眠，任务会在唤醒后补跑。`scripts\run_daily.ps1` 保留给手动运行。

> 计划任务使用 Windows 系统本地时间；请确认系统时区为北京时间（UTC+8）。`serve` 模式则读取 `config.yaml` 里的 `timezone`。

卸载：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\uninstall_tasks.ps1
```

### 方式 B：常驻调度器（跨平台）

```powershell
python -m hotmeme serve
```

进程需保持运行（可配合 `nssm`/`pm2`/systemd 做成服务）。启动时会自动补跑当天遗漏的采集并刷新当周表。

---

## 5. 配置说明（`config.yaml`）

```yaml
schedule:
  daily: "08:00"
  weekly_day: "mon"
  weekly: "08:20"

analysis:
  top_candidates: 12   # 每周输出多少条候选
  min_freq: 1          # 冷启动建议 1，稳定后调到 2-3
  min_doc_freq: 1      # 冷启动建议 1，稳定后调到 2
  baseline_weeks: 4    # 用过去几周做“新词”基线
```

### HanLP 分词 + 情感（默认启用）

```yaml
hanlp:
  enabled: true
  base_url: "https://www.hanlp.com/hanlp/v21/redirect"
  auth: ""                    # 不要填在这里
  auth_env: "HANLP_AUTH"
  timeout: 60
  batch_size: 50
```

在项目根目录 `.env` 里配置（已被 gitignore）：

```text
HANLP_AUTH=你的HanLP密钥
```

- 每天用 HanLP 对全部标题做批量分词，过滤停用词、人名/地名/机构名和 `old_words.py` 里的旧词；
- 保留的词全部写入 `每日新词` 表并附原始语境；
- 每条用例用 HanLP `sentiment_analysis` 标注情感（-1 负面 ~ +1 正面，|score|≤0.2 视为中性）。

### 可选：LLM 复核新词/热梗（默认关闭）

HanLP 分词已覆盖主链路；如需额外用大模型复核，可打开 `llm.enabled`。此时每天/每周生成候选时，会把「候选词 + 出现标题」批量送给大模型复核：

- **分词纠错**：例如把错切的 `不city` 合并为 `city不city`（纠正词必须能在标题中找到证据）
- **判断是否为新词/热梗**：普通词、新闻词、人名地名、博主 ID、错切碎片直接丢弃，**不写入候选表**
- **置信度过滤**：低于 `min_confidence` 的候选丢弃

```yaml
llm:
  enabled: true
  mode: "segment"                # segment=LLM 直接分词并只丢旧词；review=只复核 jieba 候选
  base_url: "https://dashscope.aliyuncs.com/compatible-mode/v1"
  model: "qwen4-max"             # 也可换 qwen-max / qwen-plus 降成本
  api_key: ""                    # 不要填在这里
  api_key_env: "DASHSCOPE_API_KEY"
  batch_size: 12                 # review 模式每批候选数
  segment_batch_size: 20         # segment 模式每批标题数
  min_confidence: 0.6
  on_error: "keep"               # 接口失败时保留原候选，避免自动化中断；严格模式改成 drop
```

设置 Key：

```powershell
# 项目根目录已有 .env.example，复制成 .env 后填入
Copy-Item .env.example .env
# .env 内容：DASHSCOPE_API_KEY=sk-...

# 或者临时用环境变量
$env:DASHSCOPE_API_KEY = "sk-..."
python -m hotmeme daily
```

也支持其他 OpenAI 兼容接口，例如 DeepSeek：

```yaml
llm:
  base_url: "https://api.deepseek.com"
  model: "deepseek-chat"
  api_key_env: "DEEPSEEK_API_KEY"
```

说明：

- **`mode: "segment"`（默认）**：LLM 直接对标题做语义分词，只丢弃旧词/普通词；候选由 LLM 词条统计，不再依赖 jieba 分词。
- **`mode: "review"`**：仍用 jieba 产出候选，再由 LLM 复核（兼容旧行为）。
- 审核预览：`python -m hotmeme review --date 2026-11-30` 会复制一份临时库重跑，输出 `exports/审核_热梗_*.xlsx`，**不覆盖正式周报**。
- 原始内容（items）和每日词表仍然保留，用于词频/趋势统计；**只有“候选热梗”表会被 LLM 过滤**。
- 每天约 201 条标题、每批 20 条，约 11 次请求；周报再复核一次。
- 没有配 Key 或接口失败时，自动回退到 jieba 候选，自动化不会中断。
- 不要把 Key 写进 `config.yaml` 或提交到 Git；`.env` 已在 `.gitignore` 中。

### 平台与数据源

| 平台 | 默认数据源 | 是否需要登录 |
| --- | --- | --- |
| 百度 | 百度热搜官方 JSON 接口 | 否 |
| B站 | 搜索热词 + 全站排行榜 + 热门视频 + 每周必看 | 否 |
| 微博 | 今日热榜微博榜 → 备用 JSON 镜像 →（可选）官方接口 | 否；官方接口需 cookie |
| 小红书 | 今日热榜小红书榜 →（可选）官方接口 | 否；官方接口需 cookie |

> 小红书/微博的官方接口需要登录 cookie 和请求签名，默认走「今日热榜」的公开榜单镜像（服务端渲染，稳定免登录）。如果你想用官方接口，把浏览器里的 cookie 填到 `cookies.weibo` / `cookies.xiaohongshu`，并把对应 `mode/source` 改成 `official`。cookie 也可用环境变量覆盖：`HOTMEME_WEIBO_COOKIE`、`HOTMEME_XIAOHONGSHU_COOKIE`。

### 小红书种子词

```yaml
xiaohongshu:
  seed_keywords: ["穿搭", "美妆", "美食", "旅行", "职场", "情绪"]
```

仅当热榜镜像不可用、降级到必应索引时使用，可按你的赛道修改。

---

## 6. 热梗是怎么算出来的

1. **词频**：本周标题 + 摘要中出现的次数。
2. **覆盖内容数 / 平台数**：出现在多少条内容、多少个平台，避免单榜自嗨。
3. **新词度**：与过去 `baseline_weeks` 周的历史词频对比；历史没出现过 → 新词度高。
4. **热度增幅**：本周日均出现率 ÷ 历史日均出现率。
5. **梗特征**：内置网络热梗词表 + 上下文线索（“笑死/谁懂/离谱/belike/整活……”）+ 新闻套话降权（“报名/通报/回应……”）。
6. **新词发现**：jieba 分词之外，用 **n-gram + PMI 凝聚度 + 左右邻接熵** 发现词典里没有的新组合（如 `city不city`、`松弛感`、`串麻`）。

综合得分：

```
0.33×词频 + 0.20×平台覆盖 + 0.16×新词度 + 0.10×热度增幅
+ 0.13×梗特征 + 0.08×词典未登录词
```

冷启动（第一次运行、还没有历史基线）时，只保留带“梗特征”的候选，避免退化成新闻热词榜；连续采集 2 周后，新词度和增幅会开始发挥作用。

### 用例检索

每条热梗依次从以下来源取用例，去重、相关度过滤后保留 20–30 条：

1. **B站搜索**（翻 2 页，约 40 条候选）
2. **微博搜索**（配置 cookie 时启用）
3. **必应**（精确短语 + 变体，排除百科/问答页）
4. **360 搜索**（数量不足时补量）

---

## 7. 目录结构

```
hotmeme/
├─ config.yaml              # 配置
├─ requirements.txt
├─ hotmeme/
│  ├─ cli.py                # 命令行入口
│  ├─ config.py             # 配置加载
│  ├─ http.py               # 带重试/UA 轮换的 HTTP 客户端
│  ├─ store.py              # SQLite 存储
│  ├─ text.py               # 清洗、分词、n-gram 新词发现
│  ├─ analyze.py            # 日词表、周候选、评分
│  ├─ examples.py           # 多源用例检索
│  ├─ report.py             # Excel 报表
│  ├─ scheduler.py          # APScheduler 常驻调度
│  ├─ pipeline.py           # 周流程编排
│  ├─ bing.py / so360.py    # 搜索引擎解析
│  ├─ tophub.py             # 今日热榜镜像
│  └─ collect/              # 四平台采集器
├─ scripts/                 # Windows 计划任务与运行脚本
├─ tests/                   # 单元测试
├─ data/                    # SQLite（自动生成）
├─ exports/                 # Excel 周报
└─ logs/                    # 日志
```

---

## 8. 测试

```powershell
python -m unittest discover -s tests -v
```

覆盖：文本清洗/分词/新词发现、停用词与边界过滤、周候选抽取、入库幂等、Excel 生成。

---

## 9. 已知限制与调优

1. **首周是冷启动**：没有历史基线，“新词度”会普遍偏高，候选偏少或偏保守。连续跑 2–4 周后效果最好。
2. **热榜本身以新闻为主**：遇到国考、航天发射这类新闻日，热梗信号会变弱。这是数据源特性，不是脚本故障。
3. **小红书/微博是榜单镜像**：拿到的是“话题标题”，不是笔记正文；需要正文级分析时请配置官方 cookie 或接入自己的数据源。
4. **冷门梗的用例可能不足 20 条**：脚本会尽力从 B站/微博/必应/360 补量，并在日志中告警；Excel 里保留实际条数。
5. **频率控制**：默认请求间隔 1.2–1.5 秒，请勿把 `delay` 调到 0；高频请求容易触发风控。
6. **停用词**：`hotmeme/stopwords.py` 里的 `STOPWORDS` 可按你的领域增删；`analysis.extra_stopwords` 支持配置追加。

### 推荐调优顺序

- 第 1 周：`min_freq: 1`、`min_doc_freq: 1`，先积累数据。
- 第 2–3 周：调到 `min_freq: 2`、`min_doc_freq: 2`，减少一次性噪声。
- 第 4 周后：`min_freq: 3`，`top_candidates: 10~15`，并补充你的行业停用词。

### 常见问题

**Q：周报只有 0–2 条候选？**
A：首周没有历史基线，脚本只保留带“梗特征”的词，宁缺毋滥。先连续跑 1–2 周；想看全量高频词，可把 `min_freq` 调到 1 并临时把 `analysis.min_platforms` 设为 1，或直接看“每日热词”工作表。

**Q：为什么候选里有“吐槽/纯爱/同人”这种老词？**
A：它们在本周 B 站/微博标题里高频出现，且命中梗特征词表，属于“正在被使用的梗/圈层词”。如果只想看全新词，连续采集后把 `min_freq`、`min_doc_freq` 调高，并观察“新词度”列。

**Q：可以换成抖音/知乎吗？**
A：可以。在 `hotmeme/collect/` 下新增一个采集器并在 `COLLECTORS` 注册即可，入库和分析流程不用改。

---

## 10. 合规提醒

本项目仅抓取公开热榜/公开搜索页，用于个人研究与内容选题。请遵守目标站点的 robots 协议与服务条款，不要绕过登录/付费墙、不要高频请求、不要将抓取数据用于商业转售。因使用不当产生的责任由使用者自行承担。
