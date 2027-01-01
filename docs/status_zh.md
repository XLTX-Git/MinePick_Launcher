# 项目状态

[English](status.md) | 简体中文

> 快照时间：**2026-12-04**，对应 `main` 上的 `6a04ddd`。这份文件记录一个时刻，不构成承诺：`main` 一动，
> 就重跑下面的命令，更新日期、提交号和数字，而不是相信这里写的内容。

## 仓库位置

| 项 | 值 |
|---|---|
| 分支 | `main`，与 `origin/main` 完全一致（0 ahead / 0 behind） |
| 工作树 | 干净，只有未跟踪的 `tmp/` 临时目录 |
| 最近十个提交 | 界面修复与文档：截图数据真实化、中文名限定简体、Qt 坑搬进贡献指南、术语表、README 精简、截图排版 |
| 自上次完整门槛以来的提交 | **39** 个（`ui_regression.py --quick` 最后一次全绿在 `b41bef6`） |

## 版本与发版状态

| 项 | 值 |
|---|---|
| `launcher.__version__` | **0.5.0** |
| `pyproject.toml` | **0.5.0** |
| 九份 README 的版本横幅 | **0.4.2** |
| 最新标签 | **v0.4.2** |
| `Releases/` | 2026-10-17 构建（EXE 65.2 MB、`Source_code.zip` 3.7 MB） |
| `dist/` | EXE 构建于 2026-11-22，签名 `Valid`（66.4 MB）；`Source_code.zip` 还是 2026-10-17 那份 |
| `CHANGELOG.md` | 已有「0.5.0（未发布 · 开发中）」小节 |
| `docs/release_notes_v0.5.0.md` | 已写好，中英双份，含「已知问题」小节 |

也就是说：0.5.0 的东西都在仓库里、也写清楚了，但**什么都没发布**——横幅、标签、发布工件仍全是 0.4.2。
发版步骤见 [`github_release_zh.md`](github_release_zh.md)。

## CI

`main` 上最后一次运行（`6a04ddd`）是绿的：`lint`、`test (ubuntu-latest)`、`test (windows-latest)`。
该次运行覆盖了 `@.github/ci-tests.txt` 中的 66 个文件。

快照之后，快速 CI 仍在推送到 `main`、提交 PR 和手动触发时跑子集。独立的 **Full tests** 工作流每天
北京时间 03:17（UTC 19:17）或手动触发时，在 Windows 和 Ubuntu 上运行全量 `python -m pytest -q tests`。
快速 CI 不会取消这些全量任务。

## 测试证据

- 全量套件最后一次全绿在 `b41bef6`；之后的 39 个提交没有再跑过全量。
- 期间跑过：CI 子集（820 条）在本地复现，以及改动涉及的定向套件（中文名门控 26、资源/内容/i18n 114、
  文档检查 30）。
- 「CI 绿 + 定向绿」不等于「全量绿」；发版清单要求发布前跑一次全量。

## 文档

| 项 | 位置 |
|---|---|
| Agent 手册 | `AGENTS.md`；`CLAUDE.md` 是一行 `@AGENTS.md` 导入 |
| 贡献指南 | `CONTRIBUTING.md` + `CONTRIBUTING_zh.md`，含 Qt 坑与产品红线 |
| 界面术语表 | `docs/glossary.md`，51 条，有测试对着语言表校验 |
| 技术文档 | `docs/code_signing.md`、`docs/github_release.md`、`docs/theming.md`，各有 `_zh` 版本 |
| README | 九份，精简后约 150 行，截图三行两列 |
| 截图 | `docs/screenshots/` 下 20 张，数据按 Mojang 清单与 Modrinth API 核实后重拍 |

## 已知缺口

- **当前提交没有跑过完整门槛**（见「测试证据」）。
- **发版动作**按规矩搁置：README 横幅、`tests/test_release_version.py`、标签、`Releases/`、
  GitHub Release 都等维护者发话。

## 如何更新这份文件

```powershell
git log --oneline -10                     # 看动了什么
git rev-list --count b41bef6..main        # 距上次完整门槛的提交数
python tools/ui_regression.py --quick     # 完整门槛（约 35 分钟）
python -m pytest -q                       # 全量测试（约 22 分钟）
```

然后更新顶部的日期与提交号、两张表、以及测试证据。不要再建第二份状态文档——就这一份。
