<div align="center">

# im-chatlog

本地即时通讯数据取证与关系分析工具

直接读取微信 4.x、QQ NT 与 OpenCode V2 的在线数据库，按页解密并回放 WAL，不生成明文副本。

[![PyPI](https://img.shields.io/pypi/v/im-chatlog?style=for-the-badge&logo=pypi&logoColor=white)](https://pypi.org/project/im-chatlog/)
[![Python](https://img.shields.io/pypi/pyversions/im-chatlog?style=for-the-badge&logo=python&logoColor=white)](https://pypi.org/project/im-chatlog/)
[![License](https://img.shields.io/badge/license-MITNC--1.0-7C3AED?style=for-the-badge)](LICENSE)
[![CI](https://img.shields.io/github/actions/workflow/status/Tokisaki-Galaxy/im-chatlog/tests.yml?style=for-the-badge&logo=githubactions&logoColor=white)](https://github.com/Tokisaki-Galaxy/im-chatlog/actions/workflows/tests.yml)

<img src="https://img.shields.io/badge/apsw-3.42%2B-1F5C99?style=flat-square" alt="apsw" />
<img src="https://img.shields.io/badge/zstandard-0.22%2B-1B4965?style=flat-square" alt="zstandard" />
<img src="https://img.shields.io/badge/cryptography-41%2B-6B4FBB?style=flat-square" alt="cryptography" />
<img src="https://img.shields.io/badge/httpx-0.27%2B-2563EB?style=flat-square" alt="httpx" />
<img src="https://img.shields.io/badge/openpyxl-3.1%2B-217346?style=flat-square" alt="openpyxl" />

</div>

## 核心特性

| 特性 | 说明 |
| --- | --- |
| 只读直连 | 自定义只读 VFS 按页解密在线数据库，不落地明文副本 |
| WAL 回放 | 筛选有效世代并回放已提交帧，读取客户端当前状态 |
| 只写算法 | 仓库只维护取证算法、解密解压逻辑与数据处理管道 |
| 结构化输出 | CLI 全部支持 `--json`，标准输出只包含结构化结果 |
| 合成测试 | 测试使用独立加密写出器生成样本库，不依赖真实聊天数据 |

## 架构说明

```text
im-chatlog/
├── config.json          # 本地配置，已被 .gitignore 忽略
├── src/im_chatlog/
│   ├── config.py        # 统一配置读写，原子替换
│   ├── db/              # 只读在线数据库层
│   │   ├── layout.py    # 微信与 QQ 的物理页布局
│   │   ├── cipher.py    # 密钥派生、整页解密、HMAC 校验
│   │   ├── wal.py       # WAL 世代筛选与已提交帧解析
│   │   ├── vfs.py       # 按页解密的只读 VFS 与 LRU 页缓存
│   │   └── database.py  # 只读连接与库状态
│   ├── wechat/          # 微信取证与分析模块
│   ├── qqnt/            # QQ NT 取证与分析模块
│   ├── compact/         # 平台无关的会话分片、相对时间与 token 压缩层
│   ├── merged/          # QQ 与微信跨平台合并导出
│   └── opencode/        # OpenCode V2 会话只读检索
├── tests/               # 合成加密库测试
├── pyproject.toml
└── setup.cfg
```

## 安装

```bash
pip install im-chatlog
```

或者使用 uv：

```bash
uv tool install im-chatlog
```

源码开发：

```bash
pip install -e ".[dev]"
```

## 配置

配置文件默认位置：源码检出时是仓库根目录的 `config.json`，通过 pip 或 uv 安装后是 `~/.config/im-chatlog/config.json`。当前目录存在 `config.json` 时也会优先使用。这些文件已被 `.gitignore` 屏蔽。

```json
{
  "wechat": {
    "db_dir": "Z:\\xwechat_files\\<账号>\\db_storage",
    "key": "<64 位十六进制 passphrase>"
  },
  "qqnt": {
    "uin": 10001,
    "db_dir": "Z:\\Tencent Files\\10001\\nt_qq\\nt_db",
    "output_dir": "exports",
    "databases": {
      "nt_msg.db": {"salt": "...", "key": "..."},
      "profile_info.db": {"salt": "...", "key": "..."}
    }
  }
}
```

也可以用环境变量覆盖：`IM_CHATLOG_CONFIG`、`WECHAT_DB_DIR`、`WECHAT_DB_KEY`。QQ 的密钥在首次运行时会自动从进程中提取并写回配置。

## 微信 CLI

命令入口为 `chatlog wechat`：

```bash
chatlog wechat doctor                     # 体检在线库、密钥与 WAL
chatlog wechat recent -c "张三" -n 20
chatlog wechat search -c "张三" -q "合同" -C 3
chatlog wechat rank -n 15
chatlog wechat analyze -c "张三" -o analysis.json
chatlog wechat export -c "张三" --format both
chatlog wechat sns -c "张三" --download-media
chatlog wechat media -c "张三" -o out/images    # 图片 .dat 解密
chatlog wechat voice -c "张三" -o out/voices    # 语音 SILK 转 wav
```

`voice` 默认输出 wav，需要先安装 `pilk`。不想安装额外依赖时使用 `--format silk`，只还原为标准 SILK 封装，再交给其他工具转码。

所有子命令支持 `--json`，此时标准输出只包含结构化结果，进度与警告写入标准错误。

`chatlog wechat export --format compact` 输出 UTF-8-SIG 五列紧凑 CSV（会话ID、日期、时刻、发送者、消息内容），并生成同名 `_summary.txt` 摘要。会话按 `--session-gap`（默认 30 分钟）切分，段内首条写绝对时间，其余写相对上一条消息的秒数，例如 `+12s`。摘要中的字符和 Token 统计区分原始正文、紧凑正文与完整 CSV 表格，完整表格包含表头、时间、发送者与分隔符开销。

`chatlog wechat sns` 默认生成离线 HTML。传入 `--json` 时输出机器可读动态列表，不生成 HTML。字段包含作者、正文、媒体、点赞与评论，配合 `--download-media` 会补充媒体本地路径。

## QQ NT CLI

命令入口为 `chatlog qqnt`：

```bash
chatlog qqnt doctor                       # 体检在线库、密钥与 WAL
chatlog qqnt contacts
chatlog qqnt recent -c "李四" -n 20
chatlog qqnt analyze -c "1503896033" -o metrics.json
chatlog qqnt export -c "李四" --format compact   # 公共紧凑 CSV 与摘要
chatlog qqnt export -c "李四" --format plain     # 旧版逐行绝对时间文本
```

`export --format` 支持 `compact`（默认）、`plain`、`csv`、`jsonl`。`compact` 与微信共用 `im_chatlog.compact` 处理层，输出五列紧凑 CSV 和 `_summary.txt` 摘要，会话首条写绝对时间，其余写相对秒数，可用 `--session-gap` 调整会话切分间隔；`plain` 保留旧版 `.txt` 输出。所有子命令支持 `--json`，标准输出只包含结构化结果。

### QQ 空间只读导出

QQ 空间动态通过网页接口只读导出，不需要 Playwright。

```bash
chatlog qqnt qzone login --cookie "uin=o123456; p_uin=o123456; skey=xxx; p_skey=yyy"
chatlog qqnt qzone login --qr             # 纯 HTTP 扫码，二维码保存到本地
chatlog qqnt qzone status --json
chatlog qqnt qzone logout

chatlog qqnt qzone -c "123456789" --json
chatlog qqnt qzone -c "123456789" --with-likes --json
chatlog qqnt qzone -c "123456789" -s 2026-01-01 -u 2026-12-31 --download-media -o exports/qzone
chatlog qqnt qzone --self --json
chatlog qqnt qzone --all --limit 100 --json
```

登录态默认保存在 `~/.config/im-chatlog/qzone.json`，可用 `IM_CHATLOG_QZONE_SESSION` 或 `--session-file` 覆盖。Cookie 也可以通过 `IM_CHATLOG_QZONE_COOKIE` 临时提供。

默认生成离线 HTML，传入 `--json` 时只输出机器可读动态列表，不生成 HTML。每条动态包含以下信息：

- 正文、转发内容与媒体
- 时间、评论与来源设备
- 数据来源标记

评论默认从列表和详情接口解析。需要点赞名单、点赞数和浏览数时加 `--with-likes`，会逐条调用统计接口补全。点赞列表为接口实际返回的部分时，`like_complete` 会标记为 `false`。旧列表接口被限流时会自动切换到 `feeds3_html_more` 动态流，占位正文会尝试通过详情接口补全。

该模块的请求与解析逻辑参考并适配了 MIT 协议的 `Maizone` 与 `qq_zone_api` 项目，详见 `THIRD_PARTY_NOTICES.md`。

## 跨平台合并导出

命令入口为 `chatlog merged`，把同一联系人在 QQ 与微信的私聊按时间线合并导出。误输入 `chatlog merge` 时会提示改用 `merged`：

```bash
chatlog merged export -c "张三" -s "2026-12-23 00:03:32" -u "2026-12-26 00:03:32" -o exports/merged.csv
chatlog merged export --qq "张三" --wechat "wxid_xxx" -s 2026-12-23 -u 2026-12-26 --json
chatlog merged export --wechat "张三" --format jsonl -o exports/wechat.jsonl
chatlog merged export -c "张三" --format compact -o exports/merged_compact.csv --json
```

- `-c/--contact` 同时用于 QQ 与微信；`--qq` 与 `--wechat` 分别覆盖对应平台，只指定一侧时仅导出该平台。
- 时间参数沿用 `wechat` 的别名与格式：`-s/--since/--start`、`-u/-e/--until/--end`，日期可只写到天，也可精确到秒；范围闭区间。
- `--format` 支持 `csv`（默认，UTF-8 BOM，列：序号、时间、平台、发送者、是否本人、消息类型、消息内容）、`jsonl` 与 `compact`。
- `compact` 输出 UTF-8-SIG 六列紧凑 CSV（会话ID、日期、时刻、平台、发送者、消息内容），跨平台统一按时间间隔切分会话。会话首条写绝对时刻，其余写距上一条消息的 `+秒数s` 相对时间；连续同一平台时平台列留空，同一平台切换或新会话首行重新写出平台。默认同时生成 `_summary.txt` 摘要，可用 `--no-compact-summary` 关闭，`--session-gap` 调整切分间隔。
- `--json` 输出导出摘要，包含联系信息、时间范围、各平台条数和输出路径；`compact` 额外包含 `summary_file` 与 `summary` 对象。文件内容仍写入 `-o` 指定文件。摘要中的 `raw_chars` 是原始正文，`body_chars` 是紧凑正文，`table_chars` 是完整 CSV 表格字符数。
- `-d/--db-dir/--wechat-db-dir` 可覆盖微信在线库目录；QQ 沿用配置中的账号与密钥。
- 微信图片、表情等媒体消息统一为 `[图片]`、`[表情]` 等占位，QQ 在紧凑输出中同样压缩媒体占位；系统消息标记为“系统”。

## OpenCode V2 CLI

命令入口为 `chatlog opencode`：

```bash
chatlog opencode sessions -n 20
chatlog opencode sessions -q "项目名" --json
chatlog opencode recent -s "ses_唯一前缀" -n 30
chatlog opencode search -q "关键词" -C 2 -n 20
chatlog opencode search -q "关键词" --role user --json
```

默认读取 `~/.local/share/opencode/opencode.db`，可用 `OPENCODE_DB` 或全局参数 `--db` 覆盖。只查询 V2 的 `session_v2`、`session_message`、`session_part`，提取用户正文与助手可见回复，不展开推理、工具输出、账号或凭据表。子代理会话默认不进入全局列表和检索，可通过会话 ID 单独查看。

## 开发与测试

```bash
pip install -e ".[dev]"
pytest
```

测试用独立的加密写出器合成微信与 QQ 的库文件，覆盖整页解密、密钥校验、WAL 世代筛选、页缓存、只读约束、损坏页识别以及两个客户端的端到端查询，不依赖任何真实聊天数据。

## 数据安全与规范

1. **零数据泄露**：`config.json`、导出的 `.xlsx`、`.csv` 以及所有 `.db` 均已在 `.gitignore` 中屏蔽。
2. **不写源库**：微信与 QQ 使用只读 `immutable=1` 自定义 VFS，OpenCode 在线库使用 `mode=ro` 并正常读取 WAL，工具不会修改客户端数据。
3. **纯算法开源**：仓库只维护取证算法、解密解压逻辑与数据流处理管道。

## 已知限制

库文件超过 1GiB 后会包含 SQLite 的锁字节页。4096 字节页下对应第 262145 页。SQLite 核心永远不读写这一页，库的其余部分照常可读。实测 3.2GB 的 `nt_msg.db` 能正常读出 3 万条私聊与 112 位联系人，33 张表的全表扫描全部成功。

受影响的是需要全库遍历的操作。`PRAGMA integrity_check` 会报 b-tree 重复引用，`dbstat` 直接报 `database disk image is malformed`。这类操作依赖结构自检，碰上被跳过的页就无法完成。日常的按联系人过滤、按时间排序、关键词检索不受影响。

因此工具不再因为库超过 1GiB 就拒绝连接，只在 `doctor` 里提示“含锁字节页”。自检类命令失败属于 SQLite 的保留位所致，不是工具缺陷。

## 许可协议

本项目采用 MITNC-1.0，即 MIT + NO CLAUDE License，完整条款见 `LICENSE`。第三方参考项目的 MIT 许可声明见 `THIRD_PARTY_NOTICES.md`。
