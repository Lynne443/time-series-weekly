# 时间序列预测论文周报

每周一北京时间 09:00，由 GitHub Actions 在云端检索 arXivDaily 上一自然周的 `time series forecasting` 论文并生成 PDF。无需个人电脑开机，也无需打开 Codex。

每篇内容依次为：**英文题目 → 方向 → 网站 AI 总结 → 完整中文摘要 → 原文链接 → 模型/方法框架图**。AI 总结与中文摘要直接来自网站，方向按关键词自动归类。包括检索结果中的新提交和版本更新，同一周按 arXiv ID 去重。

PDF 采用连续排版，允许摘要跨页；题目、方向和元数据与后续 AI 总结保持相邻，减少整篇论文被移到下一页造成的空白。

## 原文框架图

- 根据原文图注中的 architecture、framework、pipeline、workflow 等词自动筛选，不固定取第一张图，不生成或重画论文模型图。
- 优先获取 arXiv HTML 中的原图；多面板、矢量图和缺少 HTML 的论文尝试从原文 PDF 裁剪。
- 图放在每篇论文末尾，标注原文图号和来源链接。只做外部空白裁剪、等比例缩放与透明底转白底。
- 理论论文或统计分析论文可能不含模型框架图。未识别到或暂时无法获取时，分别说明，保留原文链接，不以实验曲线、地图等其他图片凑数。
- 图注识别是规则筛选，仍需结合原文检查图是否最合适。JSON 保留完整图注、提取方式与来源，便于复核。
- 对 arXiv 使用单连接、至少 3.1 秒请求间隔和本地缓存。图片提取失败不会删除论文，周报首页报告附图数量。
- Artifact ZIP 除 PDF、JSON 外，还包含 `assets/` 原图文件，保留相对目录可再次排版。

为已有 JSON 补图并重新排版：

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

添加后进入 **Actions → 时间序列预测论文周报 → Run workflow**，两个日期留空即可试运行上一周。日期也可成对填写 `YYYY-MM-DD`，补生成历史周期。任务变绿后，在运行页面下方 **Artifacts** 下载 ZIP，解压得到 PDF 和 JSON 检索记录。

## 定时与下载

- `0 1 * * 1` 为 UTC 每周一 01:00，即北京时间每周一 09:00。
- GitHub 定时触发可能延迟，不保证准点到分钟；可使用 Run workflow 手动补跑。
- 工作流必须在默认分支 `main` 上。
- 公共仓库连续 60 天无活动时，GitHub 可能自动停用定时工作流，需要手动重新启用。
- PDF 和 JSON 以 Actions Artifact 保存 30 天，及时下载归档。
- 调整程序或工作流并推送到 main 也会触发一次生成；修改 README 不触发。
- 检索失败、登录失败、缺少摘要或 AI 总结、PDF 内容核对失败时，工作流会失败，不发布不完整 PDF。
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
