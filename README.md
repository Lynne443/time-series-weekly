# 时间序列预测论文周报

每周一北京时间 09:00，由 GitHub Actions 在云端检索 arXivDaily 上一自然周的论文并生成 PDF。无需个人电脑开机，也无需打开 Codex。

通过 arXiv 公开 API 在人工智能（`cs.AI`）、机器学习（`cs.LG`）、多智能体（`cs.MA`）三个分类中合并检索 `time series`、`time-series`、`forecasting`、`时序` 和 `时间序列`。先按英文标题和摘要初筛，再读取 arXivDaily 详情页，结合中英文摘要筛选。聚焦时间序列预测，过滤以事件预测、视频预测等为主的结果。公开索引主要是英文，中文检索覆盖面和网站翻译全文检索有差异。检索词和分类设置在 `config.json`，各次查询和筛掉的候选保存在周报 JSON 中，便于复核。

新稿优先使用 arXivDaily 页面完整发布日期，向前多取四天候选以覆盖周末。修订稿或无完整发布日期的论文按 arXiv 更新时间（UTC）统计。公开索引仅提供当前版本，事后补跑历史周报时，后续修订可能改变入选结果。

每期按相关性精选 25 篇，优先收录标题明确以时间序列预测为主题的论文，再考虑摘要中明确研究该任务的论文和数值序列预测应用。同分时按网站日期和 arXiv ID 降序排列。可在 config.json 将 selection_target 调整为 20 到 30。网页和原文 PDF 均找不到可用框架图时，跳过该文并顺延。合格论文不足 20 篇时注明实际数量，零篇时暂停发布。

每篇依次展示**英文题目、方向、网站 AI 总结、完整中文摘要、原文链接、模型或方法框架图**。AI 总结与中文摘要直接来自网站，方向按关键词自动归类。包括检索结果中的新提交和版本更新，同一周按 arXiv ID 去重。

PDF 采用连续排版，允许摘要跨页；题目、方向和元数据与后续 AI 总结保持相邻，减少整篇论文被移到下一页造成的空白。

## 网站模型框架图

- 直接使用 arXivDaily 论文详情页“论文图片”提供的图片目录和原图地址；目录未完整时，按照网站自身加载方式读取其指定的图片来源。
- 同一篇多张图片时，按网站图注优先选模型 architecture、framework、pipeline 等框架图，排除实验曲线、地图和消融结果等。
- 网页未找到可用框架图时，尝试从论文原文 PDF 的模型框架图图注定位并裁取图片。仅在找到明确候选时附图，标明原文图号和可跳转的 PDF 页码。
- 图片放在每篇论文末尾，多面板图片按网站目录顺序附上。发布前逐张比对 PDF 中的图片与原图。图注判断仍可能有误，可通过来源链接复核。
- 对原图使用单连接、至少 3.1 秒请求间隔与本地缓存。Artifact ZIP 同时包含 PDF、JSON 和 assets/ 图片文件。

为旧 JSON 补图前，需先补齐 figure_catalog（网站图片目录）；正常检索会自动保存。已有目录可运行：

```bash
python weekly_report.py --render-json reports/time_series_forecasting_2026-11-02_2026-11-08.json --add-figures
```

## 首次配置

在仓库 **Settings → Secrets and variables → Actions → New repository secret** 中添加：

| Secret 名称 | 内容 |
| --- | --- |
| `ARXIVDAILY_USERNAME` | arXivDaily 用户名 |
| `ARXIVDAILY_PASSWORD` | arXivDaily 密码 |

凭据仅通过环境变量提供，云端会话只保存在进程内存中，不写入仓库或周报。不要上传本机 `.session.dpapi` 文件。

添加后进入 **Actions → 时间序列预测论文周报 → Run workflow**，两个日期留空即可试运行上一周。日期也可成对填写 `YYYY-MM-DD`，补生成历史周期。任务变绿后，点击运行摘要中的 **直接下载本次 PDF 周报** 即可得到 PDF，无需解压。JSON 检索记录和原图仍可在 **Artifacts** 下载 ZIP 备查。

## 定时与下载

- `0 1 * * 1` 为 UTC 每周一 01:00，即北京时间每周一 09:00。
- GitHub 定时触发可能延迟，不保证准点到分钟；可使用 Run workflow 手动补跑。
- 工作流必须在默认分支 `main` 上。
- 公共仓库连续 60 天无活动时，GitHub 可能自动停用定时工作流，需要手动重新启用。
- PDF 作为 GitHub Release 的独立附件保存，摘要链接直接下载 PDF；每次运行使用独立版本，重跑不会覆盖旧文件。公开仓库中的 PDF 附件可公开下载。
- JSON 和原图连同 PDF 仍以 Actions Artifact 保存 30 天，可按需下载归档。
- 调整程序或工作流并推送到 main 也会触发一次生成；修改 README 不触发。
- 检索失败、登录失败或 PDF 内容核对失败时停止发布。跳过网站尚未收录、缺少中文摘要或 AI 总结的候选。
- 云端首次完整运行成功后，可停用原来的本地 Codex 定时任务，避免重复运行。

## 本地运行

Python 3.12，安装 `pip install -r requirements.txt`。

Ubuntu 安装字体与渲染工具：

```bash
sudo apt-get install fonts-wqy-microhei fonts-dejavu-core poppler-utils
```

配置 `ARXIVDAILY_USERNAME`、`ARXIVDAILY_PASSWORD` 环境变量后：

```bash
python weekly_report.py --cloud
python weekly_report.py --cloud --start 2026-11-02 --end 2026-11-08
python -m unittest discover -s tests -v
python scripts/verify_report.py reports
```

Windows 也可使用原有加密会话模式：在 config.json 添加 username，执行 `python weekly_report.py --login` 后执行 `python weekly_report.py`。云端固定使用 `--cloud`，不依赖 Windows 加密 API。

可通过 `REPORT_CJK_FONT` 和 `REPORT_SYMBOL_FONT` 分别设置自定义中文字体和符号字体。生成目录为 `reports/`。无需大模型 API key。

参考：[GitHub 定时触发](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows)、[Secrets 配置](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-secrets)、[下载运行产物](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/download-workflow-artifacts)。
