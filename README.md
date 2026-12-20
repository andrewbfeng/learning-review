# learning-review · 知识图谱错题本

覆盖语文、数学、物理、历史、化学、英语和道法。按独立评分的问题保存题目与作答，通过知识图谱定位失分证据，复核后选择相似题或拔高题，并观察延时新题的表现。

**[从一份图谱到下一道练习](docs/learning.md)** · 包含八年级上册数学[示例图谱](examples/grade8-math.json)、十分钟体验流程、MCP 工具、熟练度规则、迁移与恢复说明。

**[M6 · 八年级错题采集与 MCP 指南](docs/m6.md)** · 无原答反馈、批量入库、图谱核对、附件和修订、熟练度与批量送审。

## 体验与交付

[腾讯云安装、Mac 访问、MCP 和正式发布](docs/delivery.md) · [自动化检查](https://github.com/andrewbfeng/learning-review/actions/workflows/ci.yml)

已安装的 DEMO 每十分钟检查 main，仅拉取 CI 通过且符合本机策略的版本。正式环境须人工指定同一份已体验的 DEMO 代码。本次升级需同步 Mac 适配器并刷新 MCP 专用凭据。DEMO 只使用虚构样例。

## 需求与进度

#1–#11 已通过需求评审，#12 保留 P1 小范围试做。验收状态以各 Issue 为准。

1. 从[路线图 #14](https://github.com/andrewbfeng/learning-review/issues/14)查看目标和 3 条跨功能验收路径，再看 [使用流程与七科题例](docs/requirements.md)，核对它是否符合你实际记录错题的过程。
2. 再看 [12 项需求与 53 个 ATDD 验收场景](docs/backlog.md)，或直接点击下表中的 Issue 留言。可按场景编号反馈体验结果。
3. 最后看 [技术选型、存储模型、MCP 契约与规则回放](docs/architecture.md)。技术方案将随需求调整。

| 里程碑 | 评审条目 | 建议 |
| --- | --- | --- |
| M1 图谱与错题档案 | [#1 七科记录单位](https://github.com/andrewbfeng/learning-review/issues/1) · [#2 初始化图谱](https://github.com/andrewbfeng/learning-review/issues/2) · [#3 留存作答](https://github.com/andrewbfeng/learning-review/issues/3) · [#4 隐私与备份](https://github.com/andrewbfeng/learning-review/issues/4) | 首版 |
| M2 诊断与熟练度 | [#5 失分归因](https://github.com/andrewbfeng/learning-review/issues/5) · [#6 复核纠错](https://github.com/andrewbfeng/learning-review/issues/6) · [#7 熟练度](https://github.com/andrewbfeng/learning-review/issues/7) | 首版 |
| M3 练习与反馈 | [#8 两类练习](https://github.com/andrewbfeng/learning-review/issues/8) · [#9 回查错题](https://github.com/andrewbfeng/learning-review/issues/9) · [#10 自适应选题](https://github.com/andrewbfeng/learning-review/issues/10) | 首版 |
| M4 后续增强 | [#11 图谱迁移](https://github.com/andrewbfeng/learning-review/issues/11) · [#12 间隔复习](https://github.com/andrewbfeng/learning-review/issues/12) | 可延后 |

**建议留言格式**

> 场景编号：例如 LR-01-AC01（同一材料只错一问）<br>
> 正确性：符合 / 需修改。给一个实际场景或反例。<br>
> 必要性：首版 / 延后 / 删除。说明缺少它会有什么影响。<br>
> 验收调整：希望看到什么结果？

[待评审 Issue](https://github.com/andrewbfeng/learning-review/issues?q=is%3Aissue%20is%3Aopen%20label%3A%E5%BE%85%E8%AF%84%E5%AE%A1) 是后续决策记录。确认范围后更新标签及对应文档，保留待开发项，验收完成后再关闭。里程碑仅表示分组，没有承诺日期。

**隐私提醒**　本仓库公开。请只提交虚构案例，真实试卷、学生信息、学习档案与密钥保存在仓库之外。
