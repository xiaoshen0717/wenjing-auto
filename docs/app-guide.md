# 文旌课堂 · 账号与日志工具

多账号管理 + 全量接口日志。零第三方依赖（仅 Python 标准库），CLI 与本地 Web 面板共用同一套核心。

- 接口层沿用 `wenjing_auto.py` 的逆向结论（Base、认证头、信封、401 判定、retries=3）
- 新增：账号持久化、保存时校验、切换、失效标记、逐次调用日志、日志查询统计

---

## 零、双击即用（不想碰命令行就这一节）

装好 Python 3.7+ 后（安装时勾选 **Add python.exe to PATH**），在 `app\` 里：

| 双击这个 | 得到什么 |
|---|---|
| **`文旌课堂.cmd`** | 中文菜单程序：1 添加账号 · 2 列表 · 3 切换 · 4 校验 · 5 删除 · 6 补进度 · 7 日志 · 8 面板 · 9 体检 · 0 退出 |
| **`启动面板.cmd`** | 起本地网页面板并自动开浏览器（关掉那个黑窗口 = 停面板） |
| **`安装到桌面.cmd`** | 在桌面建一个「文旌课堂」快捷方式，以后从桌面点 |

三个入口读写同一份 `accounts.json` 和同一批日志，混着用不会打架。
菜单里粘 Cookie 时直接 Ctrl+V 粘贴整条、回车即可；Cookie 永远不会显示在屏幕上，只显示 `******` 打码值。

```
菜单程序长这样：
╔════════════════════════════════════════════════════════════════════╗
║  文旌课堂 · 账号与进度工具  v1.0                                   ║
╠════════════════════════════════════════════════════════════════════╣
║  账号 2 个   当前：张三 · 网络基础（有效）                         ║
║  数据目录：%USERPROFILE%\.wenjing-auto                            ║
╚════════════════════════════════════════════════════════════════════╝

   [1] 添加账号          [2] 账号列表
   [3] 切换账号          [4] 校验全部账号
   [5] 删除账号          [6] 补课程进度
   [7] 看日志            [8] 打开本地面板
   [9] 环境体检          [0] 退出
```

---

## 目录结构

```
app\
├─ 文旌课堂.cmd      ← 双击：中文菜单程序
├─ 启动面板.cmd      ← 双击：本地网页面板 + 自动开浏览器
├─ 安装到桌面.cmd    ← 双击：建桌面快捷方式
├─ wj_tui.py         菜单程序本体（调用 wj_core）
├─ wj_core.py        核心层：异常 / 脱敏 / 日志 / 账号存储 / HTTP 客户端
├─ wj_app.py         CLI 入口（account / course / fill / log / web / doctor）
├─ wj_web.py         本地 Web 面板（http.server，单页）
├─ mock_server.py    假接口服务器（自测用，不连真站）
├─ selftest.py       一键验收（43 项，核心层）
├─ selftest_tui.py   一键验收（17 项，菜单程序）
├─ README.md         本文件
└─ accounts.json     运行时生成（在数据目录里，不在代码目录）
```

运行时数据（默认 `~/.wenjing-auto`，可用 `--home` 改）：

```
<home>/
├─ accounts.json     账号（cookie 原文 + 状态），原子写入
└─ logs/
   └─ app-YYYYMMDD.jsonl   按天轮转，默认保留 14 天
```

---

## 一、形态选择

**并行交付两种入口，同一份核心：**

| | 命令行 `wj_app.py` | Web 面板 `wj_app.py web` |
|---|---|---|
| 适合 | 批量、定时、SSH/脚本编排 | 手工粘贴 Cookie、看日志、切账号 |
| 依赖 | Python 3.7+ | 同上 + 浏览器（页面由标准库 `http.server` 提供） |
| 账号操作 | 全部命令 | 增 / 删 / 切 / 校验 |
| 日志 | `log tail` / `log stats` | 页面内 2.5 秒轮询 |

Web 面板默认只绑 `127.0.0.1`，不对外。两种形态读写同一份 `accounts.json`，可以混用。

---

## 二、运行环境与依赖

- **Python 3.7+**（已验证 3.11 / Windows 10）。无第三方包，`pip install` 什么都不用装。
- 平台：Windows / macOS / Linux。DPAPI 加密仅 Windows。
- 网络：能出网访问 `php.wenjingketang.com`；若走代理，设 `HTTPS_PROXY` 环境变量即可（标准库自动读取）。
- 终端中文：Windows 下已内置 UTF-8 控制台修复（`SetConsoleOutputCP(65001)` + `stdout.reconfigure`），无需手动 `chcp`。

环境变量（可选）：

| 变量 | 作用 | 默认 |
|---|---|---|
| `WJ_HOME` | 数据目录 | `~/.wenjing-auto` |
| `WJ_API_BASE` | 接口域名 | `https://php.wenjingketang.com` |
| `WJ_ORIGIN` | Origin / Referer | `https://school.wenjingketang.com` |

---

## 三、安装

```powershell
cd app
python -m py_compile wj_core.py wj_app.py wj_web.py   # 可选：语法自检
python wj_app.py doctor                                # 环境体检
```

把文件放在同一个目录即可，没有 `pip install`、没有虚拟环境要求。

---

## 四、怎么拿到 Cookie

1. 浏览器登录 `https://school.wenjingketang.com`
2. 打开课程页（`/learningDetail?course_id=1&...`）
3. F12 → **Network** → 过滤 `php.wenjingketang.com` → 点任意一条请求
4. **Request Headers** → 复制整条 `Cookie`（其中必须含 `user_token=think:%7B...%7D`）
5. 也可以右键该请求 → Copy → Copy as cURL，整段粘进来都行（程序只取 `user_token`）

> Cookie 里的 `think:{...token...}` 就是 `access_token` 的来源，等价于账号密码。不要贴到群里、不要提交到 Git。

---

## 五、使用

### 5.1 账号管理

```powershell
# 添加（保存时解析 access_token 并立刻调接口校验）
python wj_app.py account add --alias 张三 --cookie "user_token=think%3A%7B...%7D; ..."

# 从文件读（Cookie 很长时更省事）
python wj_app.py account add --alias 李四 --cookie-file .\lisi.txt

# 只看不校验
python wj_app.py account add --alias 王五 --cookie "..." --no-verify

# 查看全部（token / cookie 全部打码）
python wj_app.py account list
python wj_app.py account list --json

# 单个详情
python wj_app.py account show 2

# 切换（序号 / ID / 别名都认）
python wj_app.py account use 2
python wj_app.py account use 张三

# 校验（401 会把该账号标成 invalid）
python wj_app.py account check --all

# 删除
python wj_app.py account rm 王五 --yes
```

`account list` 输出示例：

```
  #  ID        别名  状态    创建时间             token
--  ---------  ----  ------  -------------------  ------------
* 1  acc_1a2b3c  张三  有效    2026-12-08 19:10:05  ******0001
  2  acc_4d5e6f  李四  已失效  2026-12-08 19:11:20  ******0002
```

`*` 是当前账号。token 只显示后 4 位，cookie 只显示字节数——原文只留在 `accounts.json` 里。

### 5.2 课程与进度

```powershell
python wj_app.py course list --course 1          # 看目录与逐节进度
python wj_app.py fill --course 1 --limit 2       # 只补前 2 节（先试跑）
python wj_app.py fill --course 1                 # 补齐整门课（fast 模式）
python wj_app.py fill --course 1 --mode sim --step 20 --interval 1.0   # 模拟观看节奏
```

`--course` 就是课程 URL 里的 `course_id`。

### 5.3 日志

```powershell
python wj_app.py log tail -n 30                          # 最近 30 条
python wj_app.py log tail -n 100 --level WARN            # 只看 WARN 及以上
python wj_app.py log tail -n 100 --account acc_1a2b3c    # 只看某个账号
python wj_app.py log stats                               # 按级别/事件/code 汇总
```

终端实时输出同时也在写文件，`--level` 控制终端门槛，`--quiet` 完全静默（只写文件）。

### 5.4 Web 面板

```powershell
python wj_app.py web --port 8899
# 浏览器打开 http://127.0.0.1:8899
```

页面左侧：添加账号（带校验）、账号卡片（切换 / 校验 / 删除）；右侧：日志流（级别 + 账号过滤）。

> 面板里的账号操作等价于命令行操作；HTTP 接口返回给浏览器的 cookie / token 同样是打码值，原文不出本机进程。

### 5.5 加密存储（可选）

```powershell
python wj_app.py --encrypt dpapi account add --alias 张三 --cookie "..."
python wj_app.py --encrypt dpapi account list
```

- `plain`（默认）：明文 JSON，POSIX 下文件权限 `0600`；Windows 下靠用户目录隔离。
- `dpapi`：Windows DPAPI（`CryptProtectData`），绑定当前 Windows 用户，拷到别的机器/别的用户下解不开。
- 标准库没有 AES，所以加密只有 DPAPI 这一条真路径；需要跨机器共享账号就继续用 `plain`，靠文件权限和磁盘加密兜底。

---

## 六、日志字段与事件

每行一条 JSON（`app-YYYYMMDD.jsonl`）：

```json
{"ts":"2026-12-08 19:16:01","level":"WARN","event":"接口调用",
 "account":"acc_fb2311","method":"POST","path":"/school/resource/videoIndex",
 "params":{"course_id":1},"code":401,"elapsed_ms":157,"attempt":1}
```

| 字段 | 含义 |
|---|---|
| `ts` | 本地时间，精确到秒 |
| `level` | DEBUG / INFO / WARN / ERROR |
| `event` | 见下表 |
| `account` | 账号 ID（`acc_xxxxxx`），无账号时 `-` |
| `method` / `path` | HTTP 方法与接口路径（含 query） |
| `params` | 请求体，敏感键名（token/cookie/password…）自动打码 |
| `code` | 业务 `code`；网络错误记 `NETERR`，HTTP 层错误记 `HTTP500` |
| `elapsed_ms` | 本次尝试耗时 |
| `attempt` | 第几次尝试（重试时递增） |

事件类型：

| event | 级别 | 触发 |
|---|---|---|
| `账号添加` / `账号更新` | INFO | add 成功 |
| `账号添加被拒绝` | ERROR | Cookie 格式非法（附原因，不含 cookie 内容） |
| `切换账号` | INFO | use |
| `删除账号` | WARN | rm（附剩余数量） |
| `接口调用` | INFO/WARN | 每次 HTTP 尝试；`code=0` 记 INFO，其余记 WARN |
| `重试` | WARN | 命中 206 / 5xx / 网络异常后重试（含 attempt） |
| `登录失效` | ERROR | `code=401`，同时把账号标为 invalid |
| `体检探针` / `面板启动` / `面板停止` | INFO | doctor / web |

**日志里不会出现**：`access_token` 原文、`user_token` 原文。验收脚本（`selftest.py` 第 11 节）会检查这一点。

轮转与保留：文件名带日期，跨天自动新文件；启动时清理超过 `keep_days`（默认 14 天）的旧文件。目录不可写时不崩溃——降级为只输出终端，并在 stderr 报明确错误。

---

## 七、错误处理约定

| 情况 | 行为 | 退出码 |
|---|---|---|
| 正常 | — | `0` |
| Cookie 格式非法（缺 `user_token` / 缺 `think:` / JSON 截断） | 拒绝保存，打印正确取法 | `2` |
| `code=401` | 账号标 `invalid`，提示重新取 Cookie，不再重试 | `3` |
| 校验后有账号失效 | `check --all` 汇总异常数 | `3` |
| 206 / 5xx / 网络抖动 | 退避重试，最多 3 次，每次一条 `重试` 日志 | — |
| 重试耗尽仍网络失败 | 打印 `网络失败：…`，不动账号数据 | `4` |
| 接口返回非 0 的其他 code | 打印 `接口错误：code=… msg=…` | `5` |
| 其他业务错误（无账号、找不到 ref、文件不可写） | 中文提示 | `1` |

所有路径都不抛 traceback 到终端；`Ctrl+C` 干净退出（`130`）。

---

## 八、自测（不需要真 Cookie）

```powershell
cd app
python selftest.py        # 核心层 43 项
python selftest_tui.py    # 菜单程序 17 项（管道喂按键，走 1/4/6/7/9 号菜单）
```

`selftest.py` 会：临时建数据目录 → 本地拉起 `mock_server.py` → 跑 43 项断言 → 清理。覆盖：

1. 空态提示、非法 Cookie 四种拒绝
2. 两个账号添加 + 保存时校验
3. 切换 / 重启后仍在（每个命令是独立进程，等于重启）
4. 业务调用产生日志、字段完整性、params 脱敏
5. 失效 Cookie：保存成功但标 invalid、调用时明确提示、`check --all` 汇总
6. 5xx + 206 触发重试并最终成功、日志有 `重试` 事件
7. 端口不通 → 提示且无 traceback
8. `log tail` / 级别过滤 / `log stats`
9. 删除账号、`doctor` 体检、doctor 不泄露 token
10. DPAPI 加密：可写、落盘已加密、可读回
11. 日志无损坏行、按天命名、无明文 token / cookie

预期输出结尾：

```
通过 43 项，失败 0 项
全部通过。
```

`selftest_tui.py` 再走一遍菜单程序：抬头渲染、空态、添加账号并校验、校验全部、拉课程目录 + 试跑 1 节、日志页、体检、正常退出；并检查落盘结构、状态字段、日志里有 `接口调用`、日志里没有明文 token。

```
通过 17 项，失败 0 项
全部通过。
```

手动验收（用真 Cookie）：

```powershell
python wj_app.py account add --alias 真号 --cookie "..."
python wj_app.py account list                 # 应有 1 条，状态"有效"
python wj_app.py account add --alias 假号 --cookie "user_token=think%3A%7B%22token%22%3A%7B%22access_token%22%3A%22fake%22%7D%7D"
                                              # 预期：校验失败 … code=401，exit=3
python wj_app.py course list --course 1        # 假号被选中时：明确提示登录失效，exit=3
python wj_app.py log tail -n 10                # 应看到 401 与 登录失效 两条
python wj_app.py account rm 假号 --yes
python wj_app.py account use 真号
```

---

## 九、风险与注意事项

1. **Cookie 等于账号**。`user_token` 里的 `access_token` 就是登录凭证，谁拿到谁能操作你的学习进度。别提交进 Git（建议 `accounts.json` 加进 `.gitignore`）、别放共享盘、别发截图（面板里已打码，但浏览器 F12 里是明文）。怀疑泄露就退出登录，让旧 token 失效。
2. **进度是可被核对的数字**。服务端保存的是逐节的 `studytime`，教师端 / 教务端能拉出详细记录。`sim` 模式会留一条平滑曲线，`fast` 模式会让一节课在几秒内从 0 跳到 100%——后者在一份"学习行为报表"里非常显眼。
3. **反作弊目前只在客户端**（禁拖动、禁倍速、播完不自动切），所以直接调接口绕得过去。但这属于"服务端暂无校验"，不是"永远没有"：平台一旦加签名、时间戳或服务端计时，本工具立刻失效。每次 `fill` 前先 `course list` 看一眼机制有没有变。
4. **改版即断**。路径（`/school/resource/*`）、字段名（`avid` / `studytime` / `lengths`）、认证头（`Guard` / `Client-Type`）任一变化都要改代码。`wj_core.py` 里这些是集中常量，改动点很集中。
5. **多账号同 IP 并发**要克制。同一出口 IP 下多个账号在同一时段刷同一门课，是最容易被关联的特征；间隔开、别并发。
6. **后果自负**。刷课可能违反平台用户协议，导致进度清零、课程判定无效、账号封禁等处理。本工具只做协议层面的自动化，不承诺任何结果，也不替你承担后果。
7. **本地面板是本机服务**。默认绑 `127.0.0.1`；如果改成 `0.0.0.0`，任何能访问该端口的人都能增删你的账号（虽然看不到明文），别这么干。

---

## 十、已知边界

- `verify()` 只用 `/school/userCourse/info?course_id=<config>` 判定有效性：`401` = 失效，其他 code 一律视为"token 有效、只是这个课程查不到"。所以 `course_id` 填错时不会误判成账号失效。
- `fill` 的 `sim` 模式是"看起来像在看"的近似，不模拟播放器的心跳时序（真实心跳是 10 秒一次）。需要更像就调 `--step 20 --interval 10`。
- `signVideo`（目录"标记"）没有并入 `fill`：它是教师端的标记位，不是进度，误调用可能改变课程状态。需要时单独调 `client.sign_video(...)`。
- 日志按天分文件、不做压缩；`keep_days` 内可能积累较多文件，量大时自行归档。
