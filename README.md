# 文旌课堂 学习进度助手

一个针对 [文旌课堂](https://school.wenjingketang.com/) 在线课程的本地学习辅助工具。纯 Python
标准库实现核心，GUI 用 `tkinter`，可打包成免安装的单文件夹 exe。

功能：多账号（账号密码登录 / Cookie 导入，密码 DPAPI 加密存本机）· 逐次接口日志 ·
拉取全部课程与章节任务并显示完成度 · 勾选要补的任务并保存计划 · 四种处理方式
（快速补齐 / 模拟进度 / 模拟真人 / 真播）· 并发 · 静默后台。

> 仅供个人学习与技术研究使用。使用前请阅读 [风险与注意事项](#六风险与注意事项)。

## 仓库结构

```
.
├─ app/                     # 主体（CLI + GUI + 任务页 + 播放器 + 自测）
│  ├─ wj_core.py            #   接口层 / 账号存储 / 日志 / 进度算法（无第三方依赖）
│  ├─ wj_gui.py             #   tkinter 图形界面（两页签：课程任务 / 账号与刷课）
│  ├─ wj_taskview.py        #   课程任务页（扫描、勾选、保存计划、并发、四种方式）
│  ├─ wj_cdp.py wj_player.py#   真播：CDP 驱动 Edge/Chrome 在真页面里播放
│  ├─ wj_browser.py         #   调起浏览器登录 / 打开课程页（可选 selenium）
│  ├─ wj_webview.py         #   内置浏览器窗口（pywebview + WebView2，可选）
│  ├─ wj_app.py wj_tui.py wj_web.py   # CLI / 文本菜单 / 本地 Web 面板
│  ├─ mock_server.py        #   假接口，端到端自测用
│  ├─ selftest.py selftest_tui.py     # 自测（79 + 17 项断言）
│  ├─ make_icon.py          #   生成 app.ico
│  └─ 打包.cmd 文旌课堂.cmd 启动面板.cmd 安装到桌面.cmd
├─ legacy/                  # 早期单文件版本（零依赖 CLI + 油猴脚本）
├─ docs/                    # 补充文档
├─ LICENSE
└─ README.md
```

## 快速开始

```bash
# 1) 环境：Python 3.7+（只用标准库，无需 pip install）
python app/wj_tui.py            # 文本菜单版
python app/wj_gui.py            # 图形界面版
python app/wj_app.py doctor     # 体检

# 2) 自测（自带假接口，不联网、不需要账号）
python app/selftest.py          # 79 项
python app/selftest_tui.py      # 17 项

# 3) 打包成 exe（需要 pip install pyinstaller）
app\打包.cmd
```

数据目录（按优先级自动选第一个可写的）：`%WJ_HOME%` → `%LOCALAPPDATA%\WenjingAuto` →
`~/.wenjing-auto` → exe 同目录 `data/` → `%TEMP%`。账号文件 `accounts.json` 里的密码用
Windows DPAPI 按本机指纹加密，换机器解不开（原本就是设计如此）。

---

针对 `https://school.wenjingketang.com/` 的本地学习辅助工具。调研时间 2026-12，站点前端版本对应当前线上打包文件。

## 一、调研结论

| 方案 | 形态 | 能否自动改进度 | 说明 |
| --- | --- | --- | --- |
| [TheSuanTou/-wenjingketang.com-](https://github.com/TheSuanTou/-wenjingketang.com-) "自动连播 Auto Next" | Chrome/Edge MV3 扩展（Release 里有 zip） | 否，只做「播完自动跳下一节」 | 真代码、真适配文旌，读取 Vue 实例的 `videoList` 调 `videoHandle()` 切课。仍需你自己把每集放完。|
| [hsjzhcq/auto-play-course](https://github.com/hsjzhcq/auto-play-course) | 油猴脚本 | 部分 | 只支持职教云 / 智慧职教 / 资源库，不认文旌。|
| [LeifWebber/online-class-hack](https://github.com/LeifWebber/online-class-hack) | JS | 部分 | 高校邦 / 国开等，无文旌适配。|
| 雨课堂、学习通、智慧树系脚本（Greasy Fork 上一堆） | 油猴 | 是（但只对各自平台） | 域名/接口完全不同，改不动。|

**结论：没有现成的「文旌课堂 刷进度」方案。** 唯一真实存在的项目只解决"连播"，进度仍需真实播放。因此这里自写两套：

- `wenjing_auto.py` —— 直连站点接口补进度（秒级 / 拟真两种模式），一次跑完整门课。
- `wenjing_autonext.user.js` —— 油猴脚本，留在页面里做真播放 + 自动连播 + 一键补齐按钮。

## 二、页面机制（逆向结果）

站点是 Vue2 + webpack 的单页应用，播放器是阿里云 Aliplayer（VOD + playauth）。

- 接口域名：`https://php.wenjingketang.com`
- 认证：Cookie `user_token`（值形如 `think:{"token":{"access_token":"..."}}`），
  前端 axios 拦截器把它拆出来塞进 `Authorization: Bearer <access_token>`，
  同时固定 `Guard: user`、`Client-Type: pc`。
- 返回信封：`{code, message, msg, data}`，`code === 0` 为成功，`401` 为登录失效。

关键接口：

| 接口 | 方法 | 参数 | 作用 |
| --- | --- | --- | --- |
| `/school/userCourse/info` | GET | `course_id` | 课程信息 |
| `/school/resource/videoIndex` | POST | `course_id` | 目录 + 进度（`list` / `video_schedule` / `can_study` / `study_tips`） |
| `/school/resource/videoRecord` | POST | `course_id`, `avid`, `studytime` | **学习进度心跳（核心）** |
| `/school/resource/videoClick` | POST | `course_id`, `avid` | 记录"点了这一集" |
| `/school/resource/getPlayAuth` | GET | `avid`, `course_id` | 取阿里云播放凭证 |
| `/school/resource/signVideo` | POST | `course_id`, `avid`, `is_sign` | 目录里的"标记"，**不是**进度 |

进度心跳：播放器 `play` 事件里 `setInterval(..., 10000)`，每 10 秒发一次
`{"course_id":1,"avid":N,"studytime":<player.getCurrentTime() 取整>}`。
`studytime` 就是当前播放秒数，**服务端直接采信，没有签名、没有 nonce、没有服务端计时校验**。

前端的三道软锁（都在客户端，只影响"人手动操作"，不影响接口调用）：

1. `seeking` 拦截：`canSeek === false` 时把进度条回拉到上次位置，防止拖进度。
2. 倍速锁：`canSeek === false` 时 `speedLevels` 只剩 `1x`。
3. `ended` 之后不自动切课，需要用户点目录。

目录结构（`videoIndex().data.list`）：

```
[{ chapter_id, fullchapter,
   video_all: [{ avid, title, hours, lengths, studytime, isfirst, is_sign }] }]
```

`lengths` = 该集总秒数，`studytime` = 已记录秒数，`video_schedule` = 课程总进度百分比。

## 三、Python 脚本

```bash
# 0) 只读：看目录与当前进度（不写任何数据）
python wenjing_auto.py --cookie "浏览器里整条 Cookie" list

# 1) 拟真模式（默认）：每 20 秒步进、间隔 1 秒，最接近真人节奏
python wenjing_auto.py --cookie "..." run

# 2) 极速模式：每集 1~2 次请求直接补满
python wenjing_auto.py --cookie "..." run --mode fast

# 3) 多门课 + 先看计划
python wenjing_auto.py --cookie "..." run --course 1 --course 2 --dry-run
```

取 Cookie：登录后按 F12 → Network → 随便点一条发往 `php.wenjingketang.com` 的请求 →
Request Headers → 复制整条 `Cookie`。或者 Application → Cookies → 复制 `user_token` 的值。
也可以 `--token` 直接给 `Authorization` 里 Bearer 后面那串，或把 Cookie 存成同目录 `cookie.txt`。

只依赖 Python 3.7+ 标准库。

带账号管理的那套（`app\wj_app.py`，与 GUI/exe 共用同一份 `accounts.json`）多了一种免 Cookie 的用法：

```bash
cd app
python wj_app.py account add --alias 张三 --user 手机号 --pwd 密码   # 走 /school/login，token 过期自动重登
python wj_app.py account add --alias 李四 --cookie "..."             # 老路子：贴 Cookie
python wj_app.py account list                                        # 看登录方式 / 打码账号 / 状态
python wj_app.py account check --all
python wj_app.py run --course 1 --mode trial
```

不带界面也能用：`python wj_tui.py`（菜单 1 → 输入 `1` 选账号密码、`2` 选 Cookie）。

## 四、油猴脚本

1. 浏览器装 Tampermonkey。
2. 新建脚本，把 `wenjing_autonext.user.js` 全文粘进去保存。
3. 打开课程视频页，右下角出现「文旌助手」面板。

功能：播完倒计时自动下一节（跨章节）、自动播放 / 静音 / 可选倍速、`Alt+Shift+N` 立即下一节、
「一键补齐本课程」按钮（走同一个 `videoRecord`，`fastStep=30` / `fastInterval=200ms`）。

## 五、图形界面版（exe）

### 5.1 现成产物

`app\dist\文旌课堂助手\` —— 双击 `文旌课堂助手.exe` 就能用，**不需要装 Python**。

| 文件 | 说明 |
| --- | --- |
| `文旌课堂助手.exe` | 主程序，约 2.7 MB |
| `_internal\` | 运行时与标准库，约 24 MB（别删） |
| `data\` | 首次运行自动生成：`accounts.json` + `logs\` |

整个文件夹约 26 MB / 950 个文件。要发给别人就**整个文件夹一起拷**（onedir 不能只拿 exe）。

### 5.2 界面怎么用

界面有两个页签：**「课程任务」**（多课程批量，见 5.7，推荐）和 **「账号与刷课」**（单课程老界面）。
两个页签共用同一份账号表与同一套核心层，随时切换。

1. **添加账号**：弹窗里有两个页签——
   - **账号密码**（推荐）：填手机号 + 密码，点「保存并校验」。程序直接调 `/school/login`
     拿 token，成功后自动建好 Cookie 记录并立即校验。token 约 7200 秒过期，过期后脚本会用
     存下的账号密码**自动重登**，不用再手动贴 Cookie。
   - **粘贴 Cookie**：微信扫码 / 短信验证码登录的走这条，粘贴整条 Cookie（须含
     `user_token=think:…`）。

   两种方式都保存在本机 `accounts.json` 里；账号列显示「登录方式」和打码后的账号
   （`138****1111`），密码在 Windows 上默认用 DPAPI 加密后落盘。可以加多个，随时「设为当前」。
2. **课程 ID**：填网址里 `course_id=` 后面的数字。
3. **方式**：
   - 试跑 1 节 —— 只补第一节，先确认接口通；
   - 快速补齐 —— 每个未完成视频直接记到 `lengths`（最快）；
   - 模拟 20s/次 —— 每节按 20 秒步进上报并 sleep，曲线更像真人。
4. **开始**：默认勾选「开始后最小化到后台（静默）」，程序 `iconify()` 缩到任务栏，前台不留窗口，
   **全程没有任何控制台黑框**。日志同时写 `data\logs\`，随时可回看。
5. **打开网页面板**：在本机起 127.0.0.1:8899 管理页，与 CLI 的 `serve` 是同一套。
6. **顶部「打开课程页」「浏览器登录」**：
   - 打开课程页 —— 用系统默认浏览器打开课程首页，供扫码/短信登录后手动取 Cookie。
   - 浏览器登录 —— 拿当前账号的 `user_token` 注入浏览器（Selenium，Edge→Chrome 自动下驱动），
     直接以已登录状态打开课程页。此功能**可选**：依赖 selenium + 浏览器驱动，环境不齐时
     会提示「环境未装好，改用：打开课程页」，不影响其余刷课功能。
     它用**独立的临时 profile**（`%TEMP%\wj_browser_edge`），不会和你已经开着的浏览器抢配置，
     因此不会再弹「现有实例正在以提升的权限运行」那种对话框；万一还是被拦，程序会自动改用
     系统浏览器打开课程页并提示你手动登录。**建议用普通权限（别用管理员）启动本程序**。
7. **添加成功后自动登录浏览器**：添加账号弹窗底部有个默认勾选的
   「添加成功后用浏览器打开课程页并注入登录态」，勾着就会在保存校验通过后顺手把浏览器
   打开成登录态（只打开、不操作，符合"登录后停止操作"）。不想让它弹浏览器就取消勾选。

### 5.3 静默到底静在哪

| 层 | 做法 |
| --- | --- |
| 进程 | `--windowed` 打包 → 没有 conhost、没有黑窗口 |
| 界面 | 点开始后 `iconify()` 缩任务栏；进度写日志文件 |
| 输出 | `wj_core` 在 frozen 下把 `stdout/stderr` 接到 devnull，库里的 `print` 不会炸 |
| 数据 | 账号/日志只落本机磁盘，只直连 `php.wenjingketang.com`，不上报任何东西 |

### 5.4 自己重新打包

直接跑 `app\打包.cmd`，或手敲：

```
cd app
python -m PyInstaller --noconfirm --onedir --windowed --name wenjing ^
  --icon app.ico --add-data "app.ico;." --hidden-import wj_web ^
  --hidden-import wj_taskview --hidden-import wj_browser ^
  --distpath dist --workpath build wj_gui.py
```

改完界面代码先自测（不开窗口，跑一遍假账号的完整流程）：

```
set WJ_SELFTEST=1
dist\文旌课堂助手\文旌课堂助手.exe
```

输出 `RESULT: PASS/FAIL`。报告写在 `%TEMP%`（写不进时退到 exe 同级、再退到数据目录）；
windowed 版没有控制台，所以以报告文件为准。自测会自己塞一个假账号，但**刷课要打到真接口**：
想让它连本地假服务，先 `python mock_server.py --port 18999`，再带上
`set WJ_API_BASE=http://127.0.0.1:18999`。

> **为什么不是单文件 exe**：onefile 每次启动都要把 26 MB 解到 `%TEMP%` 再跑，冷启动慢 2~3 秒、
> 杀软误报率更高；onedir 双击即开。真要单文件加 `--onefile` 重打包，但 `%TEMP%` 不可写的环境下
> 会直接起不来（本机就踩到了）。

### 5.5 账号密码登录（0 手贴 Cookie）

网页登录接口就是 `POST https://php.wenjingketang.com/school/login`：

```json
{"client_type": "pc", "username": "手机号", "pwd": "明文密码"}
→ {"code":0,"data":{"token":{"access_token":"…","expires_in":7200,"refresh_token":"…"}}}
```

前端随后把 token 塞进 cookie：`document.cookie = "user_token=" + encodeURIComponent("think:" + JSON.stringify({token: data.token}))`。
`wj_core.cookie_from_login()` 照抄这条逻辑，产出与手工复制**完全一致**的 Cookie 字符串，
所以后续所有解析/校验代码一行都没改。实测错误密码返回 `{"code":1,"msg":"用户名密码错误！"}`。

安全做法（都已实现）：

| 项 | 处理 |
| --- | --- |
| 传输 | 只走 HTTPS，与本机浏览器登录同一个域名，没有中间服务器 |
| 存储 | `accounts.json` 里存 `login.username` + `sealed_pwd`；Windows 默认 DPAPI
（`CryptProtectData`，绑定当前用户）加密，DPAPI 不可用时降级明文并在日志 WARN |
| 显示 | 界面/列表/日志只出现打码账号（`138****1111`）与 token 尾号，密码永不回显 |
| 过期 | 任何接口返回 401 → 自动用存下的账号密码重登一次并重试原请求，账号记录不新增 |

密码登录比贴 Cookie 的风险点：平台能看到"密码登录"的登录日志与设备指纹，行为更显眼；
且密码泄露后果比 Cookie 泄露大。**不想长期留密码就只用 Cookie 模式**（token 过期重新贴一次）。

### 5.6 数据目录优先级

`%LOCALAPPDATA%\WenjingAuto` → `~\.wenjing-auto`（旧版 CLI 位置，会自动迁移）→ exe 同级 `data\`
→ `%TEMP%\wenjing-auto`。取第一个可写的，界面底部一直显示实际用的那个。

### 5.7 课程任务页（多课程批量）

照 UnipusAI-Helper 那种「先扫全部课程、再自己勾任务」的形态做的，进「课程任务」页签：

1. **扫描全部课程** —— 先 `POST /school/userCourse/index` 拉你名下所有课程，再对每门课
   `POST /school/resource/videoIndex` 拉章节与每节进度，全部读完才建表。
2. **顶部统计**：总任务 / 已完成 / 未完成 / 完成进度（按 `lengths` 与 `studytime` 比）。
3. **左侧课程目录**：每门课显示 `已完成/总节数`，点一下跳到右侧对应位置。
4. **右侧任务表**：`课程 → 章节 → 小节` 三层，小节前面是 `☐/☑`，**点任务名那一列**就切换勾选；
   已完成的显示绿色，可以直接再刷（接口重复上报不报错）。
5. **底部**：「已选 N 项」+ 方式（快速补齐 / 模拟进度）+「开始处理」。**勾了就只跑勾的，
   什么都不勾就跑全部未完成**。底部提示行会显示 `[3/11] 课程名 小节名` 的实时进度。
6. **过滤机构码**：在数据目录下建 `config.json`，写 `{"partnercode": "MOCK00001"}`
   （取网址 `partnercode=` 后面那串）；不写就不带该参数，由服务端按登录态返回全部课程。
7. **保存任务计划**：底部「保存任务计划」把当前勾选（没勾就是全部未完成）存成该账号的计划。
   下次进来点「开始处理」，若存在已保存计划会**直接按计划跑，不用重新扫描**（快速补齐场景），
   想换任务就重新「扫描全部课程」再勾再存。

接口契约（对照前端打包文件逆向，mock 同构）：

```
POST /school/userCourse/index
     {"partnercode":"MOCK00001","keyword":"","page":1,"status":"-1","limit":200}
  →  {"code":0,"data":{"data":[{"course_id":1,"course_title":"…"}],"total":3}}
```

对应代码：`wj_core.ApiClient.course_list()` / `course_tasks()`，界面在 `wj_taskview.py`。
打包时 `wj_taskview` 走 `--hidden-import`（它是惰性导入，靠静态分析也能扫到，但显式声明更稳）。

> **关于 422「学校id不能为空」**：课程类接口（`userCourse/index`、`videoIndex` 等）还要求请求头
> 带 `Pid=<学校 id>`，值来自 `/school/user/info` 里的 `partnerUser.partner.id`。程序在登录/校验后
> 自动补齐并缓存到账号记录，Cookie 导入的账号会在首次拉课程时懒补齐；所以**课程扫描读不到课程
> 的旧 bug 就是这么来的**，现已内置处理，无需手动配置。
>
> **`/school/user/info` 必须用 POST**（前端就是 `method:"post"`，body 为空对象 `{}`）。用 GET 会被
> 后端判成参数缺失并返回非 0 code —— 真实账号「校验失败」就是踩的这个坑，现已改成 POST 并加了
> 自测断言防回退。

### 5.8 内置浏览器（WebView2）

顶部三个按钮：**浏览器登录 / 打开课程页 / 内置浏览器**。

- **内置浏览器**：用 WebView2 把文旌课堂直接嵌进一个独立窗口（`wj_webview.py`），进程内渲染，
  不起外部 Edge、不弹 UAC、不需要驱动。实现是 `pywebview` 的 `edgechromium` 后端 + 一个子进程
  （Tk 主循环占着主线程，WebView2 要独占），启动时用 `add_cookie` 把账号的 `user_token` 注入
  `.wenjingketang.com`，所以打开就是已登录状态；单独 `storage_path`，不碰你日常 Edge 的配置目录。
- **浏览器登录**：注入到你**自己的**真实浏览器（Selenium 起 Edge/Chrome，独立 `--user-data-dir`，
  不会和已开的浏览器抢配置、不再弹"现有实例以提升的权限运行"），登录态持久化在该目录里，下次直接开。
- **打开课程页**：零依赖兜底，用系统默认浏览器打开 `https://www.wenjingketang.com/newSchoolv1`。

**打包版（exe）的现实情况**：`pythonnet` 的 `netfx` 加载器在 PyInstaller 冻结进程里初始化失败——

```
RuntimeError('Failed to resolve Python.Runtime.Loader.Initialize from
  ...\_internal\pythonnet\runtime\Python.Runtime.dll')
```

DLL 哈希与源一致、`PYTHONNET_RUNTIME=netfx` 也无效，属于 pythonnet × PyInstaller 的已知坑。因此
**exe 里点「内置浏览器」会在 6 秒内自动降级**：子进程退出码非 0 → 读 `%TEMP%\wj_webview_error.txt`
的原因写进日志 → 改用「浏览器登录」（有 selenium）或「打开课程页」。不会卡住、不会静默失败。
源码运行（`python wj_gui.py`）时内置浏览器是**可用**的，见 `docs/embedded.png`。

想连 exe 也要真·内置，两条路（都需要重做，README 不假装已经做了）：

1. **Edge CDP**：`msedge --app=<url> --user-data-dir=<独立目录> --remote-debugging-port=0`，再用
   标准库 WebSocket 跑 CDP `Network.setCookie` 注入登录态。窗口是 Edge 的 `--app` 无边框窗体，观感
   接近内置，但**不是进程内**，且依赖用户机器有 Edge。
2. **Qt WebEngine 重写 GUI**：真正的进程内 Chromium，`QWebEngineCookieStore.setCookie` 注入，
   代价是 GUI 从 Tk 换成 PyQt（安装包 +120 MB 左右，工期也大）。

### 5.9 四种处理方式（快速补齐 / 模拟进度 / 模拟真人 / 真播）

同一个 `videoRecord` 接口，前三种的差别只在**上报节奏**（改的是 `wj_taskview._one_task()`
与 `wj_core.pace_real()`）；第四种「真播」干脆不自己上报，让真浏览器里的真播放器播（见 §5.11）。

| | 快速补齐 `fast` | 模拟进度 `sim` | 模拟真人 `real` |
|---|---|---|---|
| 每节请求数 | **1 次** | `(总时长−已学)/20` | `(总时长−已学)/10` |
| 2 分钟的视频 | 秒级 | 6 次 / 约 6 秒 | 12 次 / 约 **2 分钟**（真时长） |
| 60 分钟的视频 | 秒级 | 180 次 / 约 3 分钟 | 360 次 / 约 **60 分钟** |
| 服务端看到的曲线 | 0→100% 一跳 | 20 秒一级的阶梯（20 倍速） | **10 秒一级，与真实播放同频** |
| 中途停止 | 基本停不下（一节一请求） | 每步可断 | 每步可断，等待用 `stop.wait()`，秒退 |
| 适合 | 只看结果 | 折中 | 教师后台看时间分布时最像真人 |

**模拟真人怎么做的**：每前进 10 秒视频 → 上报一次 → 等 10 秒真实时间（`step * (1 ± 15%)` 抖动），
另有 2% 概率“走神”多停 15–45 秒。也就是说服务端拿到的采样间隔、步长与前端真实播放完全一致，
只有“谁在看”这一层不同。**它按真实时间跑**：一门 6 小时的课就得挂 6 小时，建议勾好任务后点「开始处理」，
程序会最小化到后台。

**参数**（一般不用动，`wj_core.REAL_*`，也可用环境变量在启动前覆盖）：

- `WJ_REAL_STEP`（默认 10）：每步多少秒视频 / 等多少秒真实时间。
- `WJ_REAL_JITTER`（默认 0.15）：间隔抖动比例，`0` = 严格整 10 秒。
- `WJ_REAL_PAUSE`（默认 0.02）：每步“走神”概率，`0` = 不停顿。

⚠️ 真人模式配**并发 > 1** 是自相矛盾的（一个人没法同时看三节课），界面会给出提醒；真要用真人模式，
并发请留 1。

### 5.10 真播模式（在真浏览器里播）

第四种方式「真播(浏览器)」：不自己发 `videoRecord`，而是**开一个真浏览器、真打开播放页、真播**，
进度心跳由页面自己上报。客户端该有的 timeupdate / seeking / 倍速 / 掉线重连全都真实发生，
服务端看到的与"人坐在电脑前看"没有区别（除了没有鼠标动作）。

**前提**：本机有 Edge 或 Chrome（自动找 `msedge.exe` / `chrome.exe`）。**不需要 selenium**——
用的是浏览器自带的调试协议（CDP），`wj_cdp.py` 里自带一个极简 WebSocket 客户端。

**它怎么工作**（`wj_player.py`）：

1. 用独立配置目录启动浏览器：`--remote-debugging-port=<空端口> --user-data-dir=<数据目录>\edge-profile`，
   不碰你日常的浏览器配置；另加 `--autoplay-policy=no-user-gesture-required`，
   否则脚本调 `video.play()` 会被自动播放策略拦掉。
2. CDP 把 `user_token` 写进 `.wenjingketang.com`，再打开
   `https://school.wenjingketang.com/video?course_id=<课>&avid=<节>`（前端就是用 `avid` 选中那一节的）。
3. 等 `<video>` 出现 → `currentTime = 已学秒数`（差 3 秒以上才 seek）→ `playbackRate = 1` → `play()`。
4. 每 2 秒读一次 `currentTime / duration / ended / paused`：界面显示「真播中：本节 45%）」，
   意外暂停会自动 `play()` 补回去，90 秒没动静就报"播放卡住了"。
5. 播完（或 `currentTime ≥ 时长−0.5`）后再等 3 秒，让页面把最后一次心跳发完，然后自动下一节。

**耗时**：等于课程总时长（这是它的代价，也是它的意义）。真播只跑单线程，并发会自动锁成 1。

**停止**：点「停止」立刻生效，浏览器会被关掉。真播期间**不要手动关那个浏览器窗口**，
否则这一节会中断（下一节会重新拉起）。

**常见报错**：

| 提示 | 原因 |
|---|---|
| 没找到 Edge/Chrome | 没装浏览器，或装在非标准路径（可用 `--browser` 思路自行指定） |
| 浏览器没能带调试端口起来 | **你已经开着一个以管理员权限运行的 Edge/Chrome**，它拦掉了脚本拉起的实例；脚本会自动退到「本次专属配置目录」→「无头」→「Chrome」，全都不行才会弹这个框 |
| 页面里没找到 `<video>` | 没登录（cookie 失效）/ 这节课没配视频 / 被登录页拦下 |
| play() 没成功 | 浏览器版本太老不支持自动播放参数 |
| 播放卡住了 | 网络断了，或视频源 403（播放凭证过期） |

**关于「调试端口没起来」**：脚本的启动顺序是

1. 默认配置目录 + 有窗口（能复用上次的登录态，最快）
2. **本次运行专属**配置目录 + 有窗口（不会和你日常的 Edge 抢锁，管理员权限的实例也拦不住）
3. 专属目录 + 无头（`--headless=new`，最不受现有实例影响）
4. 换 Chrome 再来一遍

所以正常情况你会看到它多花十几秒、然后自己把浏览器拉起来。真到了第 4 步还失败，
最简单的一招是**把 Edge 全部关掉**（任务栏右下角退出）再点开始。

### 5.11 并发（几路同时刷）

**结论：接口层没有并发闸门，可以多线。** 依据三条：

1. `POST /school/resource/videoRecord` 的 body 只有 `{course_id, avid, studytime}`——没有序号、没有
   `last_time`、没有"当前正在学哪一节"的全局会话状态。服务端按 `avid` 各自累加进度，两节同时上报
   互不覆盖，也不存在"只认最后一次"的覆盖写。
2. 前端只在播放时每 10 秒上报一次，并用 `BroadcastChannel("video_single_play")` 让同一浏览器里
   第二个标签自动暂停——这是**前端 UI 约束**，不是服务端限制：换浏览器、换设备、关标签都不受限。
3. 客户端实测（`selftest.py` 的 `[12] 并发上报`）：3 路并发把 11 节一次打完，服务端 11 条记录
   全部落库（时间戳差 < 20 ms），进度全部记满，日志 0 损坏行。

**用法**：课程任务页右下角「并发 `[1–5]` 路」，默认 1（串行）。大于 1 时按 worker 池同时上报，
底部提示行显示 `[完成 3/11 · 3 路] 课程名 小节名`；每节成功后就地标绿，统计与进度条实时更新。
建议 **2–3 路**：请求量按路数成倍上涨，平台若有同一 token 的 QPS 风控，路数越多越容易被盯上。

**代价（用之前先想清楚）**：

- **时间分布更假**。真人同一分钟只能推进一节；3 路并发等于同一分钟内三节课的时长一起涨，
  教师后台看的是每节的时间曲线，"三线齐涨"比"一条竖线"更容易被人工核对发现。
- `模拟进度` 模式并发的意义不大（本来就按 20 秒步进），但并发会让请求量按路数翻倍。
- 若平台哪天改成"同一 token 只允许一个活跃学习会话"，并发会返回非 0 code；此时降回 1 路即可，
  不影响已有进度。

## 六、风险与注意事项

1. **Cookie 就是账号**。别贴给别人、别提交到公开仓库、别用别人的脚本（很多是回传 cookie 的）。
   本目录两个脚本都只直连 `php.wenjingketang.com`，不上报任何数据。
2. **进度曲线可能被人工核对**。教师后台能看到每集的学习时长与时间分布；`fast` 模式一分钟刷完
   一门课，曲线是一条竖线，与"真实观看"差异明显。要低调就用拟真模式并把 `--interval` 调大。
3. **服务端可能改规则**。当前采信客户端 `studytime`，一旦加上服务端计时或轨迹校验，
   `fast` 模式会失效；`sim` 模式（按时间步进）比 `fast` 更抗改。
4. **接口/域名改版会打断脚本**。报 `code 401` 且没有存账号密码时是登录态过期，重新取 Cookie 即可；
   报其他 code 说明接口参数变了，需要重新对照前端打包文件。
5. **账号密码比 Cookie 更敏感**。密码登录会在平台留下登录日志（时间/IP/设备指纹），比贴 Cookie
   更容易被识别为自动化；密码本身一旦泄露影响面远大于 Cookie。不想承担就只留 Cookie 模式。
   本机的 `accounts.json` 请当密码本看待：Windows 上默认 DPAPI 加密，换机器/换用户就解不开
   （这是设计，不是故障）。
6. **课程列表可能扫不全**。`/school/userCourse/index` 会按机构码（`partnercode`）与登录态过滤；
   扫出来课程比平台上少时，先按 5.7 第 6 条把 `config.json` 里的 `partnercode` 补对，再重扫。
7. **使用后果自负**。这类自动化通常与平台服务条款相悖，被判定异常后可能清零学时、要求重修，
   具体后果由所在学校/机构与平台决定。
8. **并发不是免死金牌**。多线只解决"快"，不解决"像人"：同一分钟内多节同时推进，是最容易被
   人工核对抓到的模式。真要低调，宁可 2 路 + 隔几分钟再刷一批。
9. **浏览器登录是可选增强，别强求**。它需要 Selenium + 浏览器驱动（Edge/Chrome），装不齐就
   用「打开课程页」手动登录；这门功能不影响刷课主线，别因为它报环境错误就怀疑账号数据有问题。
   若弹出「Microsoft Edge 未响应，因为现有实例正在以提升的权限运行」：说明你机器上已有一个
   **管理员权限**的 Edge 在跑，且本程序也是提权启动的。两个办法——(a) 用普通权限（非管理员）
   重新打开本程序；(b) 直接点弹窗里的「是（Y）」让 Edge 以普通权限重启。程序已改用独立临时
   profile 规避这个冲突，但提权启动的 Edge 仍可能被系统单独拦。
10. **校验失败先看是不是 POST 问题**。`/school/user/info` 只认 POST，用 GET 会返回非 0 code
    而误判「账号无效」。当前版本已修正；若你又看到「校验失败：接口 code=…」，把 `data\logs\`
    里那行 JSON 发出来，`path` 字段能直接看出是哪个接口、什么方法。

