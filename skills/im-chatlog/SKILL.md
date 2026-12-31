---
name: im-chatlog
description: 查询、检索、导出与分析微信、QQ 聊天记录、微信朋友圈、QQ 空间动态以及 OpenCode 本地会话。用户提到聊天记录、微信消息、QQ消息、QQ空间、说说、最近消息、聊天关键词、关系分析、聊天导出、朋友圈、OpenCode 会话检索、历史对话时使用。
---

# im-chatlog

本地聊天记录工具，直接读取在线库。优先调用 CLI，不要手写数据库解析。

## 命令

- 微信：`chatlog wechat`
- QQ：`chatlog qqnt`
- 跨平台合并导出：`chatlog merged`，支持别名 `chatlog merge`
- OpenCode 会话：`chatlog opencode`

## 常用

```bash
chatlog wechat recent -c "<联系人>" -n 20 --json
chatlog wechat search -c "<联系人>" -q "<关键词>" -C 2 --json
chatlog wechat analyze -c "<联系人>" --json
chatlog wechat rank -n 15 --json
chatlog wechat export -c "<联系人>" --format compact -o <目录> --json
chatlog wechat sns -c "<联系人>" --json
chatlog wechat doctor --json

chatlog qqnt recent -c "<QQ号>" -n 20 --json
chatlog qqnt search -q "<关键词>" -C 2 --json
chatlog qqnt analyze -c "<QQ号>" --json
chatlog qqnt export -c "<QQ号>" --format compact -o <文件> --json
chatlog qqnt doctor --json
chatlog qqnt qzone -c "<QQ号或备注>" --json
chatlog qqnt qzone -c "<QQ号或备注>" --with-likes --json
chatlog qqnt qzone --self --json
chatlog qqnt qzone --all --limit 100 --json
chatlog qqnt qzone status --json

chatlog opencode sessions -n 20 --json
chatlog opencode recent -s "<会话ID前缀或标题>" -n 30 --json
chatlog opencode search -q "<关键词>" -C 2 --json

chatlog merged export -c "<联系人>" -s "<起始时间>" -u "<截止时间>" -o <文件> --json
chatlog merged export --qq "<QQ号或备注>" --wechat "<微信备注或昵称>" --format csv --json
```

## 规则

- 解析输出一律加 `--json`，需要筛选时接 `jq`。
- 参数不确定先看 `--help`。
- 工具只读本地在线库，不改原始数据。
- 微信长文本解压与会话清洗复用 `im_chatlog` 模块。
- 朋友圈 `sns --json` 返回作者、正文、媒体、点赞与评论，`--download-media` 会补充媒体本地路径。
- QQ 空间需要先登录：`chatlog qqnt qzone login --cookie "..."` 或 `chatlog qqnt qzone login --qr`，登录态保存在本地且不要提交到仓库。`qzone --json` 返回动态、转发、媒体与评论；加 `--with-likes` 会补全点赞名单、点赞数和浏览数，`like_complete` 标记点赞名单是否完整；媒体下载加 `--download-media`。
- 合并导出 `merged export` 的 `-c` 同时解析两侧；可用 `--qq`、`--wechat` 分别覆盖，只指定一侧时只导出该平台。`merge export` 是等效别名。时间支持 `-s/--since/--start`、`-u/-e/--until/--end`，精确到秒。`--json` 只输出摘要，消息写入 `-o` 文件；格式支持 `csv`、`jsonl` 与 `compact`。`compact` 输出六列紧凑 CSV（会话ID、日期、时刻、平台、发送者、消息内容），自动生成 `_summary.txt`，支持 `--session-gap` 与 `--no-compact-summary`。
- 微信、QQ 与合并导出的紧凑格式共用 `im_chatlog.compact` 公共层，按时间间隔切分会话，段内首条写绝对时间，其余写相对上一条消息的 `+秒数s`；日期或平台列留空表示沿用上一行。摘要区分原始正文、紧凑正文与完整 CSV 表格字符。QQ 保留旧版逐行文本用 `--format plain`。
- OpenCode 会话默认读取本地 `opencode.db`，自定义路径用 `chatlog opencode --db <路径> sessions --json`。
- 完整参数见 `Z:\Code\GitHub\im-chatlog\README.md`。
