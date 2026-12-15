# 自动化说明

本仓库的自动化分为两层：**GitHub Actions 云端任务**和 **DSH Go 维护代理的研究任务**。两者都不能自动确认事实或自动将待审核提名转为正式档案。

## 1. 工作流总览

| 工作流 | 文件 | 触发 | 权限 | 主要输出 |
|---|---|---|---|---|
| 仓库检查 | `.github/workflows/repo-check.yml` | push、pull_request、手动 | `contents: read` | 校验失败时阻止合并或提交可见错误 |
| Issue 分流 | `.github/workflows/issue-triage.yml` | Issue 打开、编辑、重开 | `issues: write`、`contents: read` | 标签、形式检查、隐私警示、重复提示 |
| 每日公开源监控 | `.github/workflows/daily-monitor.yml` | 每日 UTC 23:30、手动 | `contents: write`、`issues: write` | 待核查线索 Issue、监控状态哈希 |
| 每周维护报告 | `.github/workflows/weekly-report.yml` | 每周一 UTC 01:00、手动 | `contents: write`、`issues: write` | 周报文件、`reports/latest.md`、`INDEX.md`、周报 Issue |
| 来源链接核查 | `.github/workflows/link-check.yml` | 每周一 UTC 01:30、手动 | `issues: write`、`contents: read` | 链接复核 Issue |

UTC 23:30 对应北京时间次日 07:30；UTC 01:00 对应北京时间 09:00。GitHub Actions 的定时任务在高峰期可能有延迟或偶尔跳过，不应当作精确到分钟的告警系统。

## 2. 仓库检查

`scripts/validate_repo.py` 检查：

- 必需目录和基础文件是否存在；
- `records/`、`pending/` 中的文件是否符合 front matter 规范；
- `id`、`type` 与所在目录是否一致；
- 状态是否属于对应目录允许的集合；
- 是否具备全部必需章节；
- 来源数量、日期、URL 和独立性最低要求；
- 正式档案是否满足全部收录条件，以及“已更正”档案是否有更正记录；
- 内部 Markdown 链接是否指向存在的文件；
- Issue 模板 YAML 是否可解析、引用的标签是否已定义；
- 是否出现疑似身份证号、手机号、固定电话或常见令牌模式。

本地运行：

```bash
python3 -m pip install -r requirements.txt
python3 scripts/validate_repo.py
python3 -m unittest discover -s tests -v
```

## 3. Issue 分流

`scripts/issue_triage.py` 在 Issue 新建、编辑或重开时运行：

1. 根据模板标签识别提名、证据、当事人回应、纠错、状态更新；
2. 按字段清单检查必填内容；
3. 检查公开来源数量、独立域名数量和 URL；
4. 使用保守正则扫描疑似手机号、身份证号、固定电话；
5. 用 GitHub Issue 搜索尝试找出重复或高度相关的既有议题；
6. 添加 `待人工核查` 或 `证据不完整`，必要时添加 `隐私风险`、`可能重复`；
7. 写入或更新一条带标记的机器人评论，列出缺项和下一步。

**重要限制：**

- 它不验证来源内容是否真实；
- 它不读取来源页面或判断媒体是否独立；
- 它不评估公众共识；
- 它不改变 `pending/` 或 `records/` 文件；
- 自动检查通过只表示“可以进入人工核查”，不表示“已收录”。

隐私检查不能发现所有隐私内容，也不能发现图片、附件中的信息。

## 4. 每日公开源监控

`scripts/monitor_public.py` 读取 `config/monitor.yml` 中列出的公开 RSS 源，抓取最近 14 天的条目，用“抵制/拒看/拒买/退票/退捐/停捐/取消关注”等词与娱乐行业词进行保守匹配，并将新线索写入一个标记为 `线索待核查` 的 Issue。

设计原则：

- **只使用公开 RSS。** 不抓取搜索引擎结果页，不使用非官方平台接口，不绕过登录或付费墙；
- **只产生线索。** 自动监控 Issue 不代表收录、事实认定或共识评估；
- **不公开自动下结论。** Issue 只列标题、来源、日期、链接和查询来源，不写“某人已被抵制”；
- **不保存原文内容。** `data/monitor-state.json` 只保存条目哈希和日期，用于去重；
- **不自动建人物档案。** 线索需要维护者人工核查后，才可能进入 `pending/`。

当前监控范围有限：只能覆盖配置中的 RSS 源。新闻网站、微博、抖音、小红书、知乎、B站等平台的公开讨论往往没有稳定的免密 RSS 或允许机器人读取的官方接口，因此本项目**没有**声称能够自动、全面地监控这些平台。

如需扩展，必须使用平台正式授权 API 或明确允许自动读取的公开数据源，并在 `config/monitor.yml` 或 `docs/automation.md` 中记录凭据需求、速率限制和合规依据。不得用非官方接口、爬虫绕过访问控制或伪造用户身份。

## 5. 每周维护报告

`scripts/weekly_report.py`：

- 统计正式档案和待审核提名的状态分布；
- 找出到期或超期未复核的档案；
- 统计开放 Issue 中需要人工处理、证据不完整、可能重复、线索待核查、链接待核查的数量；
- 列出超过 14 天未关闭的 Issue；
- 记录最近 7 天变更的文件和监控状态；
- 生成 `reports/weekly/YYYY-MM-DD.md`、`reports/latest.md`、`INDEX.md` 和 `evidence/index.md`；
- 创建或更新 `[维护周报] YYYY-MM-DD` Issue（标签 `维护周报`）。

它不会自动改变档案状态，也不会自动关闭旧 Issue。

## 6. 来源链接核查

`scripts/check_external_links.py` 读取所有档案的来源 URL，检查可达性：

- 404/410 视为失效；
- 5xx、超时或网络错误视为无法确认；
- 401/403/429 可能只是反爬限制，不直接判定失效；
- 结果写入 Issue `[链接核查] 来源链接需复核`（标签 `链接待核查`）；
- 所有链接可达时，如存在旧的开放链接核查 Issue，会留言并关闭。

这不是对来源内容的认可，也无法保证反爬页面上的链接真实有效。

## 7. DSH Go 代理层

GitHub Actions 只做形式检查、公开源线索和周报。更广泛的新闻检索、社交平台公开内容核查、来源上下文阅读、证据整理和状态更新由 DSH Go 维护代理执行。代理层任务遵守 [项目规则](rules.md) 和 [审核标准](review-standard.md)。

截至 2026-12-15，已在 DSH Go 本机调度器中启用两项任务：

| 任务 | 计划时间（Asia/Shanghai） | 首次计划运行 | 范围 |
|---|---|---|---|
| 每日公开信息监控 | 每日 08:00 | 2026-12-16 | 检索公开新闻与讨论、核查线索、处理 Issue、跟踪到期事项 |
| 每周档案复核 | 每周一 10:00 | 2026-12-21 | 复核全部档案、回应、纠错、状态、链接，查看自动周报和失败工作流 |

两项任务均以新的 DSH Go 会话运行，并按项目规则继续维护同一仓库；具体指令包含必须阅读的规则清单、核验和推送前检查要求，以及禁止编造、禁止自动确认共识的限制。

代理层任务运行在 DSH Go 主机上；主机离线时，本地调度可能延迟或错过。GitHub Actions 的云端任务不受此限制。两层都会把结果写入仓库或 Issue，但只有代理/人工复核才能修改正式档案。

## 8. 权限和凭据

当前已具备：

- GitHub Actions 使用仓库自身的 `GITHUB_TOKEN`，按工作流声明的最小权限运行；
- 设置 `contents: write` 的工作流可以提交报告、索引和监控状态；
- 设置 `issues: write` 的工作流可以添加标签、评论和创建 Issue；
- 不使用个人令牌写入仓库，不把令牌保存进仓库文件。

当前不具备或未启用：

- 微博、抖音、小红书、知乎、B站等平台的官方 API 凭据；
- 任何付费新闻数据库、商业监测平台或第三方舆情服务的账号；
- 搜索证明、平台内部数据或删除内容的历史存档权限；
- 对人肉搜索、私密群组或登录后内容的访问；
- 对 GitHub 之外的外部账号、网站或邮件的控制权限。

这些缺口意味着监控不能声称覆盖全部公开讨论。若需接入，应向仓库所有者说明需要哪些具体平台的哪些权限、用途、保存期限和合规风险，不得用非授权抓取替代。

## 9. 手动运行

在 GitHub 仓库的 **Actions** 页面选择工作流，点击 **Run workflow**。也可以使用已认证的 GitHub API 手动触发。计划任务和手动运行使用同一套脚本。

本地可运行：

```bash
python3 scripts/build_index.py
python3 scripts/validate_repo.py
python3 scripts/monitor_public.py --dry-run
python3 scripts/weekly_report.py --no-publish
```

`--dry-run` 不创建 Issue、不写入监控状态；`--no-publish` 只生成本地报告，不调用 GitHub API。

## 10. 失败处理

- 工作流失败时，GitHub 会向有通知权限的维护者/所有者发送失败通知；日常排查由 DSH Go 负责；
- 工作流不会通过静默成功来掩盖错误：抓取失败、校验失败或 API 错误会以非零退出码结束；
- 数据源不可用、网络超时或权限不足时，应在维护报告或 Issue 中说明，不得伪造成功；
- 自动生成的报告和标签可以修正，但不得删除失败记录来掩盖问题。
