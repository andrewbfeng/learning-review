# 从开发到腾讯云体验

适用独立 Ubuntu Server 24.04，单人试用。当前使用系统 Python 3.12、SQLite、systemd 和 SSH，无需 Docker、域名或另开公网应用端口。保持 SSH 安全组只允许可信来源。只使用虚构题目，不上传真实学生资料。服务内存上限每套 256 MB，不在服务器运行模型。

## 1. 在 Mac 首次安装

在 GitHub **Actions → Learning Review CI** 确认最新 main 的 push 运行成功。Mac 需要 Git、OpenSSH、pbcopy，服务器需要 python3、openssl、curl、ss、systemd、有效 CA、能通过 HTTPS 访问 api.github.com 以及有免密 sudo 的 SSH 账户。请在腾讯云控制台核对实际用户名和 SSH 主机指纹。把下列占位值换成自己的文件名和主机；私钥始终在 Mac 上。

```bash
git clone https://github.com/andrewbfeng/learning-review.git
cd learning-review
HOST=ubuntu@YOUR_HOST
KEY="$HOME/Downloads/YOUR_PRIVATE_KEY.pem"
chmod 600 "$KEY"
bash deploy/mac.sh install "$HOST" "$KEY"
bash deploy/mac.sh demo "$HOST" "$KEY"
```

安装只传输 Git 中的 deploy 目录和 CI 定义，首次检测端口、现有目录与 GitHub 连通性，生成两份随机口令并启用 DEMO 和轮询。重装会刷新本机运维基线，先审阅代码差异。失败时用 status 查看日志，修复后重试。不会启动正式服务。脚本不安装系统依赖，也不会配置 SSH 登录权限。

demo 命令会用 DEMO 登录口令替换 Mac 剪贴板。保持该终端打开，在浏览器访问终端提示的地址，用户名为 review，粘贴口令登录。请关闭剪贴板历史和跨设备共享，粘贴后执行 `pbcopy </dev/null` 清空。不要把口令粘贴进聊天。按 Ctrl+C 关闭隧道。新终端请重新设置 HOST、KEY 并进入仓库。

## 2. DEMO 验收

1. 检查页面右上角 DEMO 及版本前缀。录入「他把伞往孩子那边挪了挪」，第 1 问「他是怎样的人？」答「关爱孩子」，选正确，保存。
2. 点「添加一问」，第 2 问「从哪句话看出来？」答「很善良」，选错误，失分原因填「缺少原文依据」。错题筛选只见第 2 问，查看同组能看到两问。
3. 重做第 2 问并答对。全部应有 3 条作答，错题仍保留原来的 1 条。关闭隧道并重新登录验证留存。空原答可以只记题，待补录可补答。「未诊断」排除有手填原因、待审提案或已确认诊断的记录。
4. 用 `bash deploy/mac.sh status "$HOST" "$KEY"` 记录对应环境、完整版本、验收结果。正式环境未开通时 18732 应显示 inactive。测试失败不要发布。

**验证自动更新（#16）**。先记录当前完整 SHA 和虚构作答。合并符合运维基线的 PR 后，在 main 的 push CI 运行期间和成功后分别查看 `status`，以更新日志的轮询时间为准。运行中应保留旧版，成功后的下一次轮询应切到新版，刷新页面后原答仍在。再等一轮应显示 `unchanged`。可在服务器上用 `systemctl show learning-review@demo.service -p InvocationID` 比较后两轮，编号应一致。若 CI 在首次轮询前已经结束，请将运行中这一项记为未观察。故障回退只在隔离环境演练。

## 3. 接入本机 Agent（可选）

**已有 Mac 客户端升级**。确认 DEMO 页面已出现「知识图谱」。核对本地分支和未提交修改，在干净的 main 上运行 `git pull --ff-only origin main`。保留原隧道，重新执行下面第三条命令，将旧版网页口令替换为权限较小的 MCP 令牌。然后重启本机 Agent 的 MCP 进程并开启新会话。此前已注册且路径不变时无须重新注册。旧版使用完整网页口令，不应继续使用。断开旧客户端不会删除此前已发送到模型的内容。


保持 DEMO 隧道开启。在第二个终端进入相同目录，设置 HOST 和 KEY，运行以下命令。需要 Python 3.12。第三条命令通过 SSH 在 Mac 的 ~/.config/learning-review 下写入权限 0600 的 DEMO 专用令牌文件。

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install mcp==1.29.0
bash deploy/mac.sh mcp-demo "$HOST" "$KEY"
```

客户端选择 stdio，command 为仓库内 .venv/bin/python 的绝对路径，args 为 client/notebook_mcp.py 的绝对路径。只授权可信 Agent。工具可读取已授权的 DEMO 记录和图谱，查询结果可能被发送给外部模型。口令不写进 MCP 参数。首次用合成题验证以下步骤。

- question_save 提交 request_id、subject、question，得到 question_id、group_id。继续添加同材料一问时沿用 group_id、subject 和 material。
- attempt_record 使用另一个 request_id、question_id、answer 和 outcome。重试相同请求得到相同编号，独立重做换编号。可选 score、total 和带时区的 occurred_at。
- notebook_query 传 mode 为「错题」，应能读回错误原答。按 group_id 查整组。每页最多 50 条，offset 分页。其余 26 个工具和授权边界见[使用说明](learning.md)。

使用本机 Codex 时，在仓库根目录执行一次注册命令，再开新会话使用工具。

```bash
codex mcp add learning-review-demo --env LR_STAGE=demo -- "$PWD/.venv/bin/python" "$PWD/client/notebook_mcp.py"
codex mcp get learning-review-demo
```

浏览器和 MCP 共用同一条隧道。已有自己建立的隧道时，用 `curl --noproxy '*' -fsS http://127.0.0.1:18731/health` 核对 demo 和版本，直接访问该地址的首页。若浏览器需要重新登录，关闭旧隧道后重新运行 demo 命令复制网页口令。MCP 令牌不能用于网页登录。隧道断开时重跑第 1 节的 demo 命令即可。运行本地 `tests/mcp_smoke.py` 前先关闭隧道，该测试也占用 18731。

## 4. 交付边界

- PR 只测试。合入 main 后执行单元、浏览器、MCP 和 systemd 定义检查。公开仓库允许服务器每约 10 分钟匿名查询一次 GitHub API。主分支 HEAD 的指定 push CI 完成且成功，才按该提交的 Git 树拉取 app 下三个文件。核对文件类型、大小、Git 对象、受保护工作流与服务定义、本机已安装的发布程序、向前提交关系和最新 HEAD。网络错误、限流、失败或过期版本均停止本轮更新。检查 `systemctl list-timers learning-review-update.timer` 和更新日志。
- 信任 GitHub HTTPS API、仓库管理员和已审阅代码。此方案不使用 GitHub 令牌、签名制品或服务器上的 Actions runner。Git 对象检查不能代替独立签名。建议在仓库设置限制 main 直接推送并要求 acceptance 检查。工作流、服务单元、更新器或应用文件列表发生变化需要人工审查并更新本机基线。首次安装前同样先审阅 main。客户端文件不会跟随服务器更新。
- 仅 /opt/learning-review/releases 下的代码可共用。DEMO 与正式分别使用本机 18731、18732，独立动态用户、/etc/learning-review 下的不同口令和 /var/lib/learning-review-demo、/var/lib/learning-review-prod 下的独立 SQLite 文件。数据不会随正式发布复制。服务只在回环地址监听，禁止暴露 HTTP 到公网。
- 切换前备份当前库并检查完整性，按环境在 /opt/learning-review/backups 各留最近 5 份，均在同机且未加密。更新器用独占锁和原子链接，重启并检查版本、环境、数据库可读。健康检查失败会切回旧代码，首次失败停止新服务。不会自动覆盖数据库。服务异常断电或更新器被强制中止后需人工核对链接、备份和服务状态。暂不支持破坏性迁移、异地备份或无人值守的数据恢复，正式存放个人资料前应先完成 #4 与恢复演练。

## 5. 人工晋级与回退

DEMO 体验通过后，在 status 核对页面版本对应的完整 40 位 SHA。以下命令会启动或替换正式服务，不能用于自动任务。再次输入相同 SHA 才执行。服务端重新检查当前 DEMO 的版本、文件 SHA-256、健康状态与正式版本的先后关系。若体验期间 DEMO 已更新，需要重新体验新版本。

```bash
bash deploy/mac.sh promote "$HOST" "$KEY" FULL_DEMO_SHA
bash deploy/mac.sh prod "$HOST" "$KEY"
```

正式环境右上角显示 PROD。首次打开应为空。核对正式版号与获批版本一致，确认两套数据互不可见。若出现回归，先在服务器执行 `sudo systemctl disable --now learning-review-update.timer`，确认没有更新进行中。通过修复或 revert PR 形成新提交，重新验证 CI，再用 `sudo systemctl start learning-review-update.service` 更新 DEMO，复验后人工晋级。最后 `sudo systemctl enable --now learning-review-update.timer`。数据问题应先停对应服务、另存现场并在隔离目录试恢复，不能靠代码回退修复数据。
