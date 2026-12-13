# 待办

[English](backlog.md) | 简体中文

> 已接受的待办，截至 **2026-12-13**，提交 `981119b`。这不是愿望清单：每一条都写明现在哪里不对、
> 「做完」是什么样、涉及哪些位置。做完就删掉，不要再长出第二份状态文档（`status.md` 是现状快照，
> 这份文件是还欠的活）。

## 本轮 - 设置页与 Java（2026-12-13 已完成）

外观 / 游戏 / 下载 / 高级四个 tab、说明文字进标签列、内存值可编辑、Java 管理移进「游戏」tab，
导航从九项减到八项，十二张已发布截图全部重拍，全量与门槛都绿。后续工作只剩下面几条。

## CR-6 - 弹窗应该显示环境（P4）

**现状** 内存、Java、模组数量、退出码都在 facts 里，却只出现在导出的文本文件里。

**做完** 弹窗里加一条紧凑的环境信息；它落地后重拍 `diagnosis_zh.png` / `diagnosis_en.png`
（标识符已经没有了）。

## DOC-2 - `status.md` 需要在发版时刷新

它按设计就是带日期的快照，里面的提交数和 CI 数字会很快过期。在发版提交里更新它，不要再建第二份状态文档。

## REL-1 - 发布 0.5.0（仅维护者可发起）

九份 README 的版本横幅、`tests/test_release_version.LAST_RELEASED`、一次全量 `pytest -q`、
`ui_regression.py --quick` 门槛、`MINE_PICK_SLOW_TESTS=1`、重建并签名的 EXE 加一次提权冒烟、
重建 `Source_code.zip`、刷新 `Releases/`、打 `v0.5.0` 标签并发布。步骤见
[`github_release_zh.md`](github_release_zh.md)。

