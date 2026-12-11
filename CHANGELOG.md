# Changelog

## 0.1.4 — 2026-12-11

- **已修复 DOI 精确命中后弹窗卡在“正在检索”的问题。** 本地看板在收到唯一匹配后，将忙碌状态从检索阶段移交给入库阶段。入库函数接管按钮禁用状态，自动核验并保存。技能文档已同步此规则和回归检查步骤。
- **实际入库验证。** 在本地类淋巴系统看板直接搜索 DOI [10.1186/s12987-026-00869-4](https://doi.org/10.1186/s12987-026-00869-4)，点击“检索并加入”后自动保存为第 53 篇，无需再次选择候选。自动核验期刊 IF 7.2（2025），分类为“干预与转化 / 综述与争论”。[期刊指标来源](https://link.springer.com/journal/12987)
- **引用图验证。** 自动新增 #53 → #34，图谱从 52 个节点、54 条边更新为 53 个节点、55 条边。文献详情与保存记录一致。[Crossref 引用证据](https://api.crossref.org/works/10.1186/s12987-026-00869-4)
- 套件更新涵盖技能流程文档和发布记录。修复及实测来自本地看板实现。

## 0.1.3 — 2026-12-11

- 更新 `literature-radar-hub` 的增量入库流程。库内无匹配时询问是否检索并加入，消歧后保存到共享文献库，自动核验期刊 IF、应用现有主题和方法分类，并更新库内引用图。记录指标年份、引用来源和证据缺口。
- 2026-12-11 在本地类淋巴系统看板完成真实入库验证。用标题片段检索并选定 DOI `10.1186/s12987-026-00770-0` 后，自动核验 IF 7.2（2025，IBBS），归为“细胞机制与 AQP4 / 示踪与流体成像”，并用 Crossref 证据新增引用边。图谱由 51 个节点、53 条边更新至 52 个节点、54 条边。
- 当时的已知问题（[已在 0.1.4 修复](#014--2026-12-11)）：实测直接用 DOI 搜索时，来源已返回结果，但弹窗停在“正在检索”。当时可用标题片段检索，再按 DOI 核对候选并点击“加入这篇”。
- 本次发布同步技能流程文档。实测来自本地看板实现。

## 0.1.1 — 2026-08-27

- 从 `xuezheng627/zotero-literature-visualizer` `main`（commit `cc698cd1af730a9b3df6fe1a774652a72b1e8b8d`）更新 Visualizer 快照。
- 合并上游 v2 的引用网络、增量 NEW 摘要、阅读状态、分享卡、Zotero 回写、公共 dashboard 组件和合成示例。
- 保留本地 MRI 期刊注册表、ZH 中文翻译闸门、每刊最多 10 篇、授权浏览器 PDF 流程及 ScienceDirect 桥接扩展。
- 增加上游 `LICENSE`、`PRIVACY.md`、工作流参考文档和 `agents/openai.yaml`。

## 0.1.0 — 2026-08-26

- 首次发布统一 Literature Radar Suite。
- 收录 `literature-radar-hub`、`nature-academic-search`、`zotero-literature-visualizer`、`daily-literature-digest`、`paper-vault` 和 `paper-close-reading`。
- 统一入口包含 Gmail connector 与 Gmail MCP/应用发送路径检查。
- 安装/更新前备份已有 Skill，个人配置、PDF、Paper Vault 数据和连接器授权不进入套件。
- `sciencedirect-live-session-fetcher` 当前未安装，清单保留可选缺失状态和浏览器 fallback。
- 增加 `TargetSkillsRoot`，允许支持 `SKILL.md` 的非 Codex Agent 指定自己的 Skill 根目录；不支持 `SKILL.md` 的 Agent 需手动转换格式。
